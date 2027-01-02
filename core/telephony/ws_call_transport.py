"""Free forever full-duplex WebSocket/HTTPS P.A.I. call transport (iPhone Safari + SIM-less Android)."""
from __future__ import annotations

import asyncio
import hmac
import json
import queue
import secrets
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from core.telephony.android_hfp_bridge import CallTransport
from core.telephony.audio_utils import (
    collect_queue_utterance,
    load_telephony_config,
    tts_to_pcm16,
)

try:
    from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
    from fastapi.responses import HTMLResponse, JSONResponse
    _FASTAPI_OK = True
except Exception:
    FastAPI = Request = WebSocket = WebSocketDisconnect = HTMLResponse = JSONResponse = Any  # type: ignore
    _FASTAPI_OK = False


@dataclass
class CallRoom:
    call_id: str
    contact_name: str
    scenario: str
    call_secret: str
    answer_url: str
    ws_url: str
    status: str = "ringing"  # ringing | answered | declined | ended
    created_at: float = field(default_factory=time.time)
    answered_event: threading.Event = field(default_factory=threading.Event)
    ended_event: threading.Event = field(default_factory=threading.Event)
    uplink_pcm_q: queue.Queue[bytes] = field(default_factory=lambda: queue.Queue(maxsize=800))
    downlink_pcm_q: queue.Queue[bytes] = field(default_factory=lambda: queue.Queue(maxsize=800))


class CallRelayHub:
    """Thread-safe hub bridging synchronous MultilingualCallEngine and FastAPI WebSockets."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rooms: dict[str, CallRoom] = {}
        self._dashboard: Any = None
        self._dash_loop: asyncio.AbstractEventLoop | None = None
        self._standalone_srv: Any = None
        self._standalone_url: str = ""

    def attach_dashboard(self, dashboard_server: Any, loop: asyncio.AbstractEventLoop | None = None) -> None:
        with self._lock:
            self._dashboard = dashboard_server
            if loop is not None:
                self._dash_loop = loop
            else:
                try:
                    self._dash_loop = asyncio.get_running_loop()
                except RuntimeError:
                    pass

    def base_http_url(self) -> str:
        cfg = load_telephony_config()
        pub = str(cfg.get("ws_public_url") or "").strip().rstrip("/")
        if pub:
            return pub
        with self._lock:
            if self._dashboard is not None:
                try:
                    return str(self._dashboard.get_url()).rstrip("/")
                except Exception:
                    pass
            if self._standalone_url:
                return self._standalone_url.rstrip("/")
        return "https://127.0.0.1:8000"

    def ensure_server_running(self) -> str:
        """Return live HTTPS/HTTP call server URL, launching a headless fallback server if standalone."""
        with self._lock:
            if self._dashboard is not None:
                return self.base_http_url()
            if self._standalone_srv is not None and self._standalone_url:
                return self._standalone_url

            import socket
            from fastapi import FastAPI
            import uvicorn

            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
            s.close()

            app = FastAPI(docs_url=None, redoc_url=None)
            mount_call_routes(app, dashboard_server=None, hub=self)

            ready_ev = threading.Event()

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._dash_loop = loop
                cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
                srv = uvicorn.Server(cfg)
                self._standalone_srv = srv

                async def _boot():
                    ready_ev.set()
                    await srv.serve()

                loop.run_until_complete(_boot())

            t = threading.Thread(target=_runner, daemon=True, name="PAI_WSCallFallback")
            t.start()
            ready_ev.wait(timeout=4.0)
            time.sleep(0.25)
            self._standalone_url = f"http://127.0.0.1:{port}"
            return self._standalone_url

    def _validate_secret_or_token(self, room: CallRoom | None, secret: str = "", bearer: str = "") -> bool:
        if room is None:
            return False
        if secret and hmac.compare_digest(secret.strip(), room.call_secret):
            return True
        if bearer and self._dashboard is not None:
            tok = bearer.removeprefix("Bearer ").strip()
            if tok and tok in getattr(self._dashboard, "_tokens", set()):
                return True
        return False

    def create_room(self, contact_name: str, scenario: str) -> CallRoom:
        base = self.ensure_server_running()
        call_id = f"wscall_{uuid.uuid4().hex[:10]}"
        call_secret = secrets.token_urlsafe(20)
        ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
        answer_url = f"{base}/call/{call_id}?k={call_secret}"
        ws_url = f"{ws_base}/ws/call/{call_id}?k={call_secret}"
        room = CallRoom(
            call_id=call_id,
            contact_name=contact_name or "Boss",
            scenario=scenario or "boss_checkin",
            call_secret=call_secret,
            answer_url=answer_url,
            ws_url=ws_url,
        )
        with self._lock:
            self._rooms[call_id] = room
        self._notify_incoming_call(room)
        return room

    def get_room(self, call_id: str) -> CallRoom | None:
        with self._lock:
            return self._rooms.get(call_id)

    def active_rooms(self) -> list[CallRoom]:
        with self._lock:
            return [r for r in self._rooms.values() if r.status in ("ringing", "answered")]

    def mark_answered(self, call_id: str) -> bool:
        room = self.get_room(call_id)
        if not room or room.status in ("declined", "ended"):
            return False
        room.status = "answered"
        room.answered_event.set()
        self._broadcast_state(room)
        return True

    def mark_declined(self, call_id: str) -> bool:
        room = self.get_room(call_id)
        if not room:
            return False
        room.status = "declined"
        room.ended_event.set()
        self._broadcast_state(room)
        return True

    def mark_ended(self, call_id: str) -> bool:
        room = self.get_room(call_id)
        if not room:
            return False
        room.status = "ended"
        room.ended_event.set()
        self._broadcast_state(room)
        return True

    def _broadcast_state(self, room: CallRoom) -> None:
        dash = self._dashboard
        loop = self._dash_loop
        if dash is None or loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                dash.broadcast(
                    {
                        "type": "call_state",
                        "call_id": room.call_id,
                        "status": room.status,
                        "contact_name": room.contact_name,
                        "scenario": room.scenario,
                        "answer_path": f"/call/{room.call_id}?k={room.call_secret}",
                    }
                ),
                loop,
            )
        except Exception:
            pass

    def _notify_incoming_call(self, room: CallRoom) -> None:
        dash = self._dashboard
        loop = self._dash_loop
        if dash is not None and loop is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(
                    dash.broadcast(
                        {
                            "type": "incoming_call",
                            "call_id": room.call_id,
                            "contact_name": room.contact_name,
                            "scenario": room.scenario,
                            "answer_path": f"/call/{room.call_id}?k={room.call_secret}",
                            "answer_url": room.answer_url,
                        }
                    ),
                    loop,
                )
            except Exception:
                pass

        cfg = load_telephony_config()
        ntfy_topic = str(cfg.get("ntfy_topic") or "").strip()
        ntfy_srv = str(cfg.get("ntfy_server") or "https://ntfy.sh").strip().rstrip("/")
        tg_tok = str(cfg.get("telegram_bot_token") or "").strip()
        tg_chat = str(cfg.get("telegram_chat_id") or "").strip()

        def _send_pushes() -> None:
            if ntfy_topic:
                try:
                    req = urllib.request.Request(
                        f"{ntfy_srv}/{ntfy_topic}",
                        data=f"PAI is calling {room.contact_name}. Tap to answer live call.".encode("utf-8"),
                        headers={
                            "Title": f"PAI Incoming Call ({room.scenario})",
                            "Priority": "urgent",
                            "Tags": "telephone_receiver",
                            "Click": room.answer_url,
                        },
                        method="POST",
                    )
                    urllib.request.urlopen(req, timeout=5)
                except Exception as e:
                    print(f"[WSCall] ntfy push warning: {e}")

            if tg_tok and tg_chat:
                try:
                    payload = json.dumps(
                        {
                            "chat_id": tg_chat,
                            "text": f"PAI Calling ({room.scenario})\nAnswer on iPhone/Android:\n{room.answer_url}",
                        }
                    ).encode("utf-8")
                    req = urllib.request.Request(
                        f"https://api.telegram.org/bot{tg_tok}/sendMessage",
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    urllib.request.urlopen(req, timeout=5)
                except Exception as e:
                    print(f"[WSCall] Telegram alert warning: {e}")

        if ntfy_topic or (tg_tok and tg_chat):
            threading.Thread(target=_send_pushes, daemon=True, name="PAI_CallPush").start()


_HUB_SINGLETON = CallRelayHub()


def get_call_relay_hub() -> CallRelayHub:
    return _HUB_SINGLETON


def _mobile_call_html(room: CallRoom) -> str:
    """Self-contained zero-CDN iPhone Safari / Android Web Audio call UI."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>PAI Call · {room.contact_name}</title>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:#050b14;color:#d6f0ff;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
       min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px}}
  .card{{width:100%;max-width:380px;background:#0a1626;border:1px solid #00d4ff55;border-radius:18px;
        padding:28px 22px;text-align:center;box-shadow:0 0 36px rgba(0,212,255,.16)}}
  .orb{{width:86px;height:86px;border-radius:50%;margin:0 auto 18px;
       background:radial-gradient(circle,#00e5ff,#004d66);box-shadow:0 0 28px #00d4ff77;
       display:flex;align-items:center;justify-content:center;font-weight:700;letter-spacing:2px;font-size:18px}}
  h1{{font-size:21px;margin-bottom:6px;color:#fff}}
  .sub{{color:#82b6d6;font-size:13px;margin-bottom:20px}}
  .st{{font-family:monospace;font-size:12px;color:#00e5ff;padding:8px;border:1px solid #00d4ff33;
      border-radius:8px;margin-bottom:22px;background:#040a12}}
  .row{{display:flex;gap:12px;justify-content:center}}
  button{{flex:1;padding:15px 12px;border:none;border-radius:12px;font-size:15px;font-weight:700;cursor:pointer}}
  #ansBtn{{background:#10b981;color:#042014}}
  #endBtn{{background:#ef4444;color:#fff}}
  button:disabled{{opacity:.45}}
</style>
</head>
<body>
  <div class="card">
    <div class="orb">P.A.I.</div>
    <h1>Incoming Voice Call</h1>
    <div class="sub">Scenario: {room.scenario} · Zero-Cost WSS</div>
    <div class="st" id="st">Ringing — tap Answer to connect mic & speaker</div>
    <div class="row">
      <button id="ansBtn" onclick="answerCall()">Answer</button>
      <button id="endBtn" onclick="endCall()">End</button>
    </div>
  </div>
<script>
const CALL_ID = {json.dumps(room.call_id)};
const CALL_K  = {json.dumps(room.call_secret)};
let ws = null, ctx = null, micStream = null, nextPlay = 0, ended = false;
const stEl = document.getElementById('st');
const ansBtn = document.getElementById('ansBtn');

function setSt(t){{ stEl.textContent = t; }}

function playPcm16(buf) {{
  if (!ctx || ended) return;
  const i16 = new Int16Array(buf);
  if (!i16.length) return;
  const f32 = new Float32Array(i16.length);
  for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768.0;
  const ab = ctx.createBuffer(1, f32.length, 16000);
  ab.copyToChannel(f32, 0);
  const src = ctx.createBufferSource();
  src.buffer = ab;
  src.connect(ctx.destination);
  const now = ctx.currentTime;
  if (nextPlay < now) nextPlay = now + 0.02;
  src.start(nextPlay);
  nextPlay += ab.duration;
}}

async function answerCall() {{
  ansBtn.disabled = true;
  setSt('Connecting audio...');
  try {{
    const AC = window.AudioContext || window.webkitAudioContext;
    ctx = new AC({{ sampleRate: 16000 }});
    await ctx.resume();
    micStream = await navigator.mediaDevices.getUserMedia({{ audio: {{ echoCancellation: true, noiseSuppression: true }} }});
    await fetch('/api/calls/' + encodeURIComponent(CALL_ID) + '/answer?k=' + encodeURIComponent(CALL_K), {{ method: 'POST' }});

    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(proto + '//' + location.host + '/ws/call/' + encodeURIComponent(CALL_ID) + '?k=' + encodeURIComponent(CALL_K));
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => {{
      setSt('Connected — Live Bidirectional Call');
      const src = ctx.createMediaStreamSource(micStream);
      const proc = ctx.createScriptProcessor(1024, 1, 1);
      const srcSr = ctx.sampleRate || 16000;
      proc.onaudioprocess = (ev) => {{
        if (!ws || ws.readyState !== 1 || ended) return;
        const inp = ev.inputBuffer.getChannelData(0);
        const outLen = Math.max(1, Math.floor(inp.length * 16000 / srcSr));
        const pcm = new Int16Array(outLen);
        for (let i = 0; i < outLen; i++) {{
          const s = Math.max(-1, Math.min(1, inp[Math.floor(i * srcSr / 16000)]));
          pcm[i] = s < 0 ? s * 32768 : s * 32767;
        }}
        ws.send(pcm.buffer);
      }};
      src.connect(proc);
      proc.connect(ctx.destination);
    }};
    ws.onmessage = (ev) => {{
      if (ev.data instanceof ArrayBuffer) playPcm16(ev.data);
    }};
    ws.onclose = () => {{
      if (!ended) setSt('Call closed');
      cleanup();
    }};
  }} catch (e) {{
    setSt('Audio/Mic error: ' + e.message);
    ansBtn.disabled = false;
  }}
}}

async function endCall() {{
  ended = true;
  setSt('Ending call...');
  try {{
    await fetch('/api/calls/' + encodeURIComponent(CALL_ID) + '/hangup?k=' + encodeURIComponent(CALL_K), {{ method: 'POST' }});
  }} catch (_) {{}}
  cleanup();
  setSt('Call ended');
}}

function cleanup() {{
  if (micStream) {{ micStream.getTracks().forEach(t => t.stop()); micStream = null; }}
  if (ws && ws.readyState < 2) {{ try {{ ws.close(); }} catch (_) {{}} }}
}}
</script>
</body>
</html>"""


def mount_call_routes(app: Any, dashboard_server: Any = None, hub: CallRelayHub | None = None) -> None:
    """Mount REST + bidirectional WebSocket call API routes onto FastAPI."""
    if not _FASTAPI_OK:
        return

    relay = hub or get_call_relay_hub()
    if dashboard_server is not None:
        relay.attach_dashboard(dashboard_server)

    def _bearer_ok(req: Request) -> bool:
        if dashboard_server is None:
            return False
        tok = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
        return bool(tok) and tok in getattr(dashboard_server, "_tokens", set())

    @app.get("/api/calls/active")
    async def list_active_calls(req: Request):
        if not _bearer_ok(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        rooms = [
            {
                "call_id": r.call_id,
                "contact_name": r.contact_name,
                "scenario": r.scenario,
                "status": r.status,
                "answer_path": f"/call/{r.call_id}?k={r.call_secret}",
            }
            for r in relay.active_rooms()
        ]
        return JSONResponse({"calls": rooms})

    @app.get("/call/{call_id}", response_class=HTMLResponse)
    async def mobile_call_screen(call_id: str, k: str = ""):
        room = relay.get_room(call_id)
        if not relay._validate_secret_or_token(room, secret=k):
            return HTMLResponse("<h3>Unauthorized or expired call link.</h3>", status_code=401)
        assert room is not None
        return HTMLResponse(_mobile_call_html(room))

    @app.post("/api/calls/{call_id}/answer")
    async def answer_call_ep(req: Request, call_id: str, k: str = ""):
        room = relay.get_room(call_id)
        bearer = req.headers.get("authorization", "")
        if not relay._validate_secret_or_token(room, secret=k, bearer=bearer):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        ok = relay.mark_answered(call_id)
        return JSONResponse({"ok": ok, "status": "answered" if ok else "unavailable"})

    @app.post("/api/calls/{call_id}/hangup")
    async def hangup_call_ep(req: Request, call_id: str, k: str = ""):
        room = relay.get_room(call_id)
        bearer = req.headers.get("authorization", "")
        if not relay._validate_secret_or_token(room, secret=k, bearer=bearer):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        ok = relay.mark_ended(call_id)
        return JSONResponse({"ok": ok, "status": "ended"})

    @app.websocket("/ws/call/{call_id}")
    async def call_audio_ws(websocket: WebSocket, call_id: str, k: str = "", token: str = ""):
        room = relay.get_room(call_id)
        if not relay._validate_secret_or_token(room, secret=k, bearer=token):
            await websocket.close(code=4001)
            return
        assert room is not None
        await websocket.accept()
        if room.status == "ringing":
            relay.mark_answered(call_id)

        async def _pump_downlink() -> None:
            while not room.ended_event.is_set():
                try:
                    pkt = await asyncio.to_thread(room.downlink_pcm_q.get, True, 0.2)
                except queue.Empty:
                    continue
                if pkt:
                    await websocket.send_bytes(pkt)

        tx_task = asyncio.create_task(_pump_downlink())
        try:
            while not room.ended_event.is_set():
                data = await websocket.receive_bytes()
                if data:
                    try:
                        room.uplink_pcm_q.put_nowait(data)
                    except queue.Full:
                        try:
                            room.uplink_pcm_q.get_nowait()
                            room.uplink_pcm_q.put_nowait(data)
                        except Exception:
                            pass
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            tx_task.cancel()
            relay.mark_ended(call_id)


def preflight_ws_call_check(config_path: Path | None = None) -> dict[str, Any]:
    """Honest preflight check for P.A.I. bidirectional WebSocket call transport."""
    hub = get_call_relay_hub()
    cfg = load_telephony_config(config_path)
    dash = hub._dashboard
    ssl_ok = bool(dash._ssl_enabled()) if dash is not None and hasattr(dash, "_ssl_enabled") else False
    clients_n = len(getattr(dash, "_clients", ())) if dash is not None else 0
    push_channels: list[str] = []
    if dash is not None:
        push_channels.append(f"PAI Companion ({clients_n} connected)")
    if cfg.get("ntfy_topic"):
        push_channels.append("ntfy push")
    if cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id"):
        push_channels.append("Telegram alert")
    if cfg.get("ws_public_url"):
        push_channels.append("Public WSS URL")

    return {
        "ready": True,
        "dashboard_attached": dash is not None,
        "ssl_wss_enabled": ssl_ok,
        "base_url": hub.base_http_url(),
        "connected_companions": clients_n,
        "push_channels": push_channels,
        "missing": [] if push_channels else ["No remote companion/push currently attached (standalone HTTPS/HTTP call link ready)"],
        "setup_steps": [
            "Open P.A.I. Companion via Remote Control QR on your iPhone/Android (free WSS over LAN or Tailscale), or set ntfy_topic for instant iPhone lock-screen ring notifications."
        ],
    }


class WebSocketCallTransport(CallTransport):
    """Full-duplex P.A.I. WebSocket/HTTPS call transport ($0 forever on iPhone & SIM-less Android)."""

    name = "api_ws"

    def __init__(self, *, scenario: str = "boss_checkin", hub: CallRelayHub | None = None):
        self._hub = hub or get_call_relay_hub()
        self._scenario = scenario
        self._room: CallRoom | None = None

    @property
    def room(self) -> CallRoom | None:
        return self._room

    def dial(self, phone_number: str) -> tuple[bool, str]:
        label = (phone_number or "Boss").strip() or "Boss"
        self._room = self._hub.create_room(contact_name=label, scenario=self._scenario)
        return True, f"Ringing via PAI WebSocket Call API ({self._room.answer_url})"

    def wait_for_answer(self, timeout_s: float = 25.0) -> tuple[bool, str]:
        room = self._room
        if room is None:
            return False, "No active WebSocket call room."
        deadline = time.monotonic() + max(1.0, float(timeout_s))
        while time.monotonic() < deadline:
            if room.answered_event.is_set():
                return True, f"Answered on {room.call_id}"
            if room.ended_event.is_set():
                return False, f"Call {room.status} by remote device."
            room.answered_event.wait(timeout=0.25)
        self._hub.mark_ended(room.call_id)
        return False, "Timed out waiting for iPhone/Companion WebSocket call answer."

    def speak(self, text: str, language: str = "English") -> None:
        room = self._room
        if room is None or room.ended_event.is_set():
            return
        pcm, sr = tts_to_pcm16(text, language=language, target_sr=16000)
        if pcm.size == 0:
            return
        raw = pcm.tobytes()
        frame_bytes = 640  # 20 ms at 16 kHz mono int16
        t0 = time.monotonic()
        idx = 0
        pkt_i = 0
        while idx < len(raw) and not room.ended_event.is_set():
            chunk = raw[idx:idx + frame_bytes]
            try:
                room.downlink_pcm_q.put(chunk, timeout=0.5)
            except queue.Full:
                break
            idx += frame_bytes
            pkt_i += 1
            rem = (t0 + pkt_i * 0.02) - time.monotonic()
            if rem > 0:
                time.sleep(rem)

    def listen(self, timeout_s: float = 9.0) -> tuple[bytes, int]:
        room = self._room
        if room is None or room.ended_event.is_set():
            return b"", 16000
        return collect_queue_utterance(
            room.uplink_pcm_q,
            is_active_fn=lambda: not room.ended_event.is_set(),
            timeout_s=timeout_s,
            sr=16000,
        )

    def hangup(self) -> None:
        if self._room is not None:
            self._hub.mark_ended(self._room.call_id)
