"""Multi-transport zero-cost telephony tests: SIP/RTP loopback, Full-Duplex WS API & iPhone Phone Link preflight."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import queue
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.phone_call import _resolve_contact_target, _select_transport, phone_call
from core.security import SecurityManager
from core.telephony.audio_utils import (
    RmsVadCollector,
    load_telephony_config,
    pcm16_to_ulaw,
    resample_pcm16,
    save_telephony_config,
    ulaw_to_pcm16,
)
from core.telephony.call_session import MultilingualCallEngine
from core.telephony.iphone_phonelink_bridge import preflight_iphone_phonelink_check
from core.telephony.sip_transport import SipVoipTransport, normalize_sip_uri, preflight_sip_check
from core.telephony.ws_call_transport import CallRelayHub, WebSocketCallTransport, mount_call_routes


def _voiced_pcm16(freq: float = 440.0, dur_s: float = 0.25, sr: int = 16000) -> np.ndarray:
    t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False)
    return (np.sin(2.0 * math.pi * freq * t) * 14000.0).astype(np.int16)


class TestTelephonyMultiTransport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_tel_multi_"))

    def test_ulaw_codec_roundtrip_and_vad(self):
        pcm = _voiced_pcm16(440.0, 0.2, 8000)
        ulaw = pcm16_to_ulaw(pcm)
        self.assertEqual(len(ulaw), len(pcm))
        dec = ulaw_to_pcm16(ulaw)
        corr = float(np.corrcoef(pcm.astype(np.float64), dec.astype(np.float64))[0, 1])
        self.assertGreater(corr, 0.995)

        rs16 = resample_pcm16(dec, 8000, 16000)
        self.assertEqual(rs16.size, dec.size * 2)

        vad = RmsVadCollector(sr=16000, min_voiced_frames=4, silence_frames_stop=4)
        blk = 320
        voiced = _voiced_pcm16(440.0, 0.16, 16000)
        for i in range(0, len(voiced), blk):
            vad.push_chunk(voiced[i:i + blk])
        sil = np.zeros(blk, dtype=np.int16)
        done = False
        for _ in range(6):
            if vad.push_chunk(sil):
                done = True
                break
        self.assertTrue(done)
        wav, sr = vad.finish_wav()
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(sr, 16000)

    def test_config_persistence_and_secret_masking(self):
        cfg_file = self.tmp / "api_keys.json"
        save_telephony_config(
            {
                "sip_server": "sip.linphone.org",
                "sip_username": "pai_bot",
                "sip_password": "super_secret_pw",
                "sip_default_target": "sip:boss@sip.linphone.org",
            },
            config_path=cfg_file,
        )
        loaded = load_telephony_config(cfg_file)
        self.assertEqual(loaded["sip_username"], "pai_bot")
        self.assertEqual(loaded["sip_default_target"], "sip:boss@sip.linphone.org")

        with patch("core.telephony.audio_utils._api_keys_path", return_value=cfg_file):
            sm = SecurityManager()
            sm.mode = "creator"
            msg = phone_call(
                {
                    "action": "configure_transport",
                    "default_transport": "sip_voip",
                    "sip_password": "another_secret_value",
                },
                security_manager=sm,
            )
            self.assertNotIn("another_secret_value", msg)
            self.assertIn("[SECRET]", msg)
            chk = preflight_sip_check(cfg_file)
            self.assertTrue(chk["ready"])

            # Reject corrupted double-pasted SIP URIs before saving or dialing
            self.assertEqual(
                normalize_sip_uri("sip:probanjee@sip.lprobanjee@sip.linphone.orginphone.org"),
                "",
            )
            bad_msg = phone_call(
                {
                    "action": "configure_transport",
                    "sip_default_target": "sip:probanjee@sip.lprobanjee@sip.linphone.orginphone.org",
                },
                security_manager=sm,
            )
            self.assertIn("Invalid iPhone Target SIP URI", bad_msg)
            self.assertEqual(load_telephony_config(cfg_file)["sip_default_target"], "sip:boss@sip.linphone.org")

    def test_sip_rtp_real_loopback_bidirectional_call(self):
        # Spin up a real UDP RFC 3261 + RTP peer on 127.0.0.1
        sip_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sip_srv.bind(("127.0.0.1", 0))
        sip_srv.settimeout(4.0)
        sip_port = int(sip_srv.getsockname()[1])

        rtp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rtp_srv.bind(("127.0.0.1", 0))
        rtp_srv.settimeout(3.0)
        rtp_port = int(rtp_srv.getsockname()[1])

        rx_rtp_packets: list[bytes] = []
        server_saw_bye = threading.Event()
        stop_ev = threading.Event()

        def _sip_server():
            peer_rtp_addr = None
            nonce = "pai_test_nonce_123"
            while not stop_ev.is_set():
                try:
                    data, addr = sip_srv.recvfrom(8192)
                except socket.timeout:
                    continue
                except Exception:
                    break
                txt = data.decode("utf-8", errors="ignore")
                head = txt.split("\r\n\r\n", 1)[0]
                lines = head.split("\r\n")
                req_line = lines[0]
                hdrs = {}
                for ln in lines[1:]:
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        hdrs[k.strip().lower()] = v.strip()
                method = req_line.split(" ", 1)[0].upper()
                via = hdrs.get("via", "")
                frm = hdrs.get("from", "")
                to = hdrs.get("to", "")
                cid = hdrs.get("call-id", "")
                cseq = hdrs.get("cseq", "")

                if method == "REGISTER":
                    if "authorization" not in hdrs:
                        resp = "\r\n".join([
                            "SIP/2.0 401 Unauthorized",
                            f"Via: {via}", f"From: {frm}", f"To: {to}",
                            f"Call-ID: {cid}", f"CSeq: {cseq}",
                            f'WWW-Authenticate: Digest realm="sip.linphone.org", nonce="{nonce}", algorithm=MD5, qop="auth"',
                            "Content-Length: 0",
                        ]) + "\r\n\r\n"
                    else:
                        resp = "\r\n".join([
                            "SIP/2.0 200 OK",
                            f"Via: {via}", f"From: {frm}", f"To: {to};tag=srvreg1",
                            f"Call-ID: {cid}", f"CSeq: {cseq}",
                            "Content-Length: 0",
                        ]) + "\r\n\r\n"
                    sip_srv.sendto(resp.encode("utf-8"), addr)
                elif method == "INVITE":
                    m_ip = re.search(r"^c=IN\s+IP4\s+([^\r\n]+)", txt, re.M)
                    m_pt = re.search(r"^m=audio\s+(\d+)", txt, re.M)
                    if m_ip and m_pt:
                        peer_rtp_addr = ("127.0.0.1", int(m_pt.group(1)))
                    # Send 180 Ringing then 200 OK with SDP
                    ring = "\r\n".join([
                        "SIP/2.0 180 Ringing",
                        f"Via: {via}", f"From: {frm}", f"To: {to};tag=iphone1",
                        f"Call-ID: {cid}", f"CSeq: {cseq}", "Content-Length: 0",
                    ]) + "\r\n\r\n"
                    sip_srv.sendto(ring.encode("utf-8"), addr)
                    sdp = (
                        "v=0\r\n"
                        "o=iPhone 1 1 IN IP4 127.0.0.1\r\n"
                        "s=Linphone iOS\r\n"
                        "c=IN IP4 127.0.0.1\r\n"
                        "t=0 0\r\n"
                        f"m=audio {rtp_port} RTP/AVP 0\r\n"
                        "a=rtpmap:0 PCMU/8000\r\n"
                    )
                    ok = "\r\n".join([
                        "SIP/2.0 200 OK",
                        f"Via: {via}", f"From: {frm}", f"To: {to};tag=iphone1",
                        f"Call-ID: {cid}", f"CSeq: {cseq}",
                        f"Contact: <sip:boss@127.0.0.1:{sip_port}>",
                        "Content-Type: application/sdp",
                        f"Content-Length: {len(sdp)}",
                    ]) + "\r\n\r\n" + sdp
                    sip_srv.sendto(ok.encode("utf-8"), addr)
                elif method == "ACK":
                    # Drain outbound RTP from PAI and inject callee PCMU RTP reply back to PAI
                    def _rtp_io():
                        deadline = time.monotonic() + 1.8
                        while time.monotonic() < deadline and not stop_ev.is_set():
                            try:
                                pkt, _ = rtp_srv.recvfrom(2048)
                                rx_rtp_packets.append(pkt)
                                if len(rx_rtp_packets) >= 3:
                                    break
                            except socket.timeout:
                                continue
                            except Exception:
                                break
                        # Send 12 voiced PCMU frames + 8 silence frames -> triggers PAI VAD clean finish
                        if peer_rtp_addr:
                            voice8 = _voiced_pcm16(520.0, 0.24, 8000)
                            sil8 = np.zeros(160 * 18, dtype=np.int16)
                            ulaw_stream = pcm16_to_ulaw(np.concatenate([voice8, sil8]))
                            ts = 0
                            seq = 1
                            for off in range(0, len(ulaw_stream), 160):
                                chunk = ulaw_stream[off:off + 160]
                                if len(chunk) < 160:
                                    break
                                hdr = struct.pack("!BBHII", 0x80, 0, seq, ts, 0xCAFEBABE)
                                try:
                                    rtp_srv.sendto(hdr + chunk, peer_rtp_addr)
                                except Exception:
                                    break
                                seq += 1
                                ts += 160
                                time.sleep(0.01)

                    threading.Thread(target=_rtp_io, daemon=True).start()
                elif method == "BYE":
                    ok = "\r\n".join([
                        "SIP/2.0 200 OK",
                        f"Via: {via}", f"From: {frm}", f"To: {to}",
                        f"Call-ID: {cid}", f"CSeq: {cseq}", "Content-Length: 0",
                    ]) + "\r\n\r\n"
                    sip_srv.sendto(ok.encode("utf-8"), addr)
                    server_saw_bye.set()

        srv_t = threading.Thread(target=_sip_server, daemon=True)
        srv_t.start()

        cfg = {
            "sip_server": "127.0.0.1",
            "sip_port": sip_port,
            "sip_transport": "udp",
            "sip_domain": "sip.linphone.org",
            "sip_username": "pai_bot",
            "sip_password": "secret",
            "sip_default_target": "sip:boss@sip.linphone.org",
            "sip_register": True,
        }
        tr = SipVoipTransport(cfg=cfg)
        synth_pcm = _voiced_pcm16(440.0, 0.14, 8000)

        with patch("core.telephony.audio_utils.load_telephony_config", return_value=cfg), \
             patch("core.telephony.sip_transport.load_telephony_config", return_value=cfg), \
             patch("core.telephony.sip_transport.discover_public_rtp_endpoint", side_effect=lambda s, **kw: ("127.0.0.1", int(s.getsockname()[1]))), \
             patch("core.telephony.sip_transport.tts_to_pcm16", return_value=(synth_pcm, 8000)):
            ok_d, _ = tr.dial("sip:boss@sip.linphone.org")
            self.assertTrue(ok_d)
            ok_a, _ = tr.wait_for_answer(timeout_s=5.0)
            self.assertTrue(ok_a)
            tr.speak("Hello, boss. Are you busy?", language="English")
            wav_b, sr = tr.listen(timeout_s=3.5)
            tr.hangup()

        self.assertGreaterEqual(len(rx_rtp_packets), 3)
        self.assertTrue(wav_b.startswith(b"RIFF"))
        self.assertEqual(sr, 16000)
        self.assertTrue(server_saw_bye.wait(timeout=2.0))
        stop_ev.set()
        sip_srv.close()
        rtp_srv.close()

    def test_websocket_call_api_bidirectional_and_auth(self):
        hub = CallRelayHub()
        app = FastAPI()
        mount_call_routes(app, dashboard_server=None, hub=hub)
        client = TestClient(app)
        hub._standalone_url = "http://testserver"
        hub._standalone_srv = object()

        tr = WebSocketCallTransport(scenario="mail_shortlist", hub=hub)
        ok_d, dial_msg = tr.dial("Boss iPhone")
        self.assertTrue(ok_d)
        self.assertIn("/call/", dial_msg)
        room = tr.room
        self.assertIsNotNone(room)

        # Auth check: bad secret must be denied (401)
        bad_page = client.get(f"/call/{room.call_id}?k=wrong")
        self.assertEqual(bad_page.status_code, 401)
        good_page = client.get(f"/call/{room.call_id}?k={room.call_secret}")
        self.assertEqual(good_page.status_code, 200)
        self.assertIn("Incoming Voice Call", good_page.text)

        # Answer via REST + stream bidirectional PCM via WebSocket
        ans_res = client.post(f"/api/calls/{room.call_id}/answer?k={room.call_secret}")
        self.assertEqual(ans_res.status_code, 200)
        self.assertTrue(ans_res.json()["ok"])
        ok_w, _ = tr.wait_for_answer(timeout_s=2.0)
        self.assertTrue(ok_w)

        received_downlink = bytearray()
        ws_done = threading.Event()

        def _client_ws():
            with client.websocket_connect(f"/ws/call/{room.call_id}?k={room.call_secret}") as ws:
                # 1. Read TTS downlink frames from PAI
                for _ in range(3):
                    chunk = ws.receive_bytes()
                    received_downlink.extend(chunk)
                # 2. Send voiced PCM16 uplink + trailing silence back to PAI
                v = _voiced_pcm16(500.0, 0.24, 16000)
                s = np.zeros(320 * 18, dtype=np.int16)
                stream = np.concatenate([v, s]).tobytes()
                for off in range(0, len(stream), 640):
                    ws.send_bytes(stream[off:off + 640])
                ws_done.wait(timeout=3.0)

        t_ws = threading.Thread(target=_client_ws, daemon=True)
        t_ws.start()

        synth_pcm16 = _voiced_pcm16(350.0, 0.08, 16000)
        with patch("core.telephony.ws_call_transport.tts_to_pcm16", return_value=(synth_pcm16, 16000)):
            tr.speak("Nvidia shortlisted you!", language="English")
            wav_up, sr_up = tr.listen(timeout_s=3.5)
        ws_done.set()
        tr.hangup()
        t_ws.join(timeout=2.0)

        self.assertGreater(len(received_downlink), 0)
        self.assertTrue(wav_up.startswith(b"RIFF"))
        self.assertEqual(sr_up, 16000)

    def test_iphone_phonelink_honest_preflight_and_routing(self):
        # Empty/unmatched sounddevice must never falsely claim iPhone HFP is ready
        fake_devs = [
            {"name": "Headphones (PartyPal 50 Hands-Free)", "max_input_channels": 1, "max_output_channels": 1, "default_samplerate": 16000},
        ]
        with patch("sounddevice.query_devices", return_value=fake_devs):
            chk = preflight_iphone_phonelink_check()
            self.assertFalse(chk["ready"])

        # Fake paired iPhone HFP device cleanly detects ready=True
        fake_iphone = [
            {"name": "Paired iPhone Hands-Free HF Audio", "max_input_channels": 1, "max_output_channels": 1, "default_samplerate": 16000},
        ]
        with patch("sounddevice.query_devices", return_value=fake_iphone), \
             patch("core.telephony.iphone_phonelink_bridge.is_phonelink_installed", return_value=True):
            chk2 = preflight_iphone_phonelink_check()
            self.assertTrue(chk2["ready"])

        # Routing: hermetic auto-select checks (SIP ready -> sip_voip, SIP unset -> api_ws, unbacked PSTN -> honest fail)
        self.assertEqual(normalize_sip_uri("boss@sip.linphone.org"), "sip:boss@sip.linphone.org")
        with patch("actions.phone_call.load_telephony_config", return_value={"default_transport": "auto", "sip_default_target": ""}), \
             patch("actions.phone_call.preflight_iphone_phonelink_check", return_value={"ready": False, "missing": ["unpaired"]}), \
             patch("actions.phone_call.preflight_hardware_check", return_value={"ready": False, "missing": ["no sim"]}):
            with patch("actions.phone_call.preflight_sip_check", return_value={"ready": True, "sip_default_target": "sip:boss@sip.linphone.org"}):
                tr_sip, tgt_sip, _ = _select_transport(
                    "auto", scenario="boss_checkin", phone_num="", sip_uri="", target_raw="boss"
                )
                self.assertIsNotNone(tr_sip)
                self.assertEqual(tr_sip.name, "sip_voip")
                self.assertEqual(tgt_sip, "sip:boss@sip.linphone.org")

            with patch("actions.phone_call.preflight_sip_check", return_value={"ready": False, "missing": ["unset"], "sip_default_target": ""}):
                tr_ws, tgt_ws, err_ws = _select_transport(
                    "auto", scenario="boss_checkin", phone_num="", sip_uri="", target_raw="boss"
                )
                self.assertIsNotNone(tr_ws)
                self.assertEqual(tr_ws.name, "api_ws")

                tr_pstn, _, err_pstn = _select_transport(
                    "auto", scenario="third_party_relay", phone_num="+919876543210", sip_uri="", target_raw="+919876543210"
                )
                self.assertIsNone(tr_pstn)
                self.assertIn("No cellular carrier bridge ready", err_pstn)

    def test_dashboard_server_skips_occupied_port_pair_cleanly(self):
        from dashboard.server import DashboardServer, _pick_free_port_pair
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.bind(("0.0.0.0", 0))
        busy_port = int(holder.getsockname()[1])
        holder.listen(1)
        try:
            picked = _pick_free_port_pair(base_port=busy_port, need_alias=True)
            self.assertGreater(picked, busy_port)
        finally:
            holder.close()
        srv = DashboardServer()
        srv._port = picked
        self.assertIn(f":{picked}", srv.get_url())

    def test_real_unmocked_confirm_gate_sync_and_callback_modes(self):
        from core import confirm as confirm_gate

        shown_payloads: list[dict] = []
        shown_banners: list[tuple[str, str]] = []

        def _fake_show_draft(p: dict) -> None:
            shown_payloads.append(dict(p))
            threading.Timer(0.05, lambda: confirm_gate.resolve(True, "Edited live opener")).start()

        def _fake_show_confirm(title: str, detail: str) -> None:
            shown_banners.append((title, detail))
            threading.Timer(0.05, lambda: confirm_gate.resolve(True)).start()

        confirm_gate.bind(show=_fake_show_confirm, hide=lambda: None, log=lambda _m: None, show_draft=_fake_show_draft)
        try:
            # Exact synchronous shape used by phone_call / social / workflows
            dec = confirm_gate.request_draft(
                title="CONFIRM OUTBOUND CALL (SIP_VOIP)",
                channel="phone call",
                recipient="Boss (sip:probanjee@sip.linphone.org)",
                incoming_text="Scenario: boss_checkin | Transport: sip_voip",
                initial_text="Hello, boss. Are you busy?",
                timeout=5.0,
            )
            self.assertTrue(dec["approved"])
            self.assertEqual(dec["text"], "Edited live opener")
            self.assertEqual(shown_payloads[-1]["draft"], "Hello, boss. Are you busy?")

            # Exact synchronous shape used by desktop_agent
            ok_risk = confirm_gate.request("CONFIRM HIGH-RISK DESKTOP ACTION", "Allow click?", timeout=5.0)
            self.assertTrue(ok_risk)
            self.assertEqual(shown_banners[-1][0], "CONFIRM HIGH-RISK DESKTOP ACTION")

            # Live non-blocking phone_call confirmation must return CONFIRMATION_PENDING immediately
            # so Gemini Live voice sessions never freeze, then run call on resolve(True).
            called_ev = threading.Event()
            dialed_targets: list[str] = []

            class _QuickFakeTr:
                name = "sip_voip"

                def dial(self, tgt: str):
                    dialed_targets.append(tgt)
                    called_ev.set()
                    return False, "Simulated dial stop"

                def hangup(self):
                    pass

            sm = SecurityManager()
            sm.mode = "creator"
            confirm_gate.bind(
                show=_fake_show_confirm,
                hide=lambda: None,
                log=lambda _m: None,
                show_draft=lambda p: shown_payloads.append(dict(p)),
            )
            with patch("core.telephony.call_session._CALL_LOG_PATH", self.tmp / "call_logs.json"), \
                 patch("actions.phone_call._select_transport", return_value=(_QuickFakeTr(), "sip:probanjee@sip.linphone.org", "")):
                t0 = time.monotonic()
                out = phone_call(
                    {"action": "place_call", "contact_name": "Boss", "scenario": "boss_checkin"},
                    security_manager=sm,
                )
                elapsed = time.monotonic() - t0
                self.assertIn("CONFIRMATION_PENDING", out)
                self.assertLess(elapsed, 1.0)
                confirm_gate.resolve(True, "Hello, boss. Live confirm test.")
                self.assertTrue(called_ev.wait(timeout=3.0))
                self.assertEqual(dialed_targets, ["sip:probanjee@sip.linphone.org"])
        finally:
            confirm_gate.bind(show=None, hide=None, log=None, show_draft=None)


if __name__ == "__main__":
    unittest.main()
