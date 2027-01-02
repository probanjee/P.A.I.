"""Offline local LLM (Ollama) + local Windows SAPI STT/TTS + local tool execution for PAI."""
from __future__ import annotations

import base64
from collections import deque
import io
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable
import wave

import numpy as np
import requests
import sounddevice as sd

from core.emotion import infer_emotion_from_text
from core.wake_word import is_standby_phrase

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
_SAMPLE_RATE = 16000
_SUBFRAME_SAMPLES = 256
_SUBFRAME_SECS = _SUBFRAME_SAMPLES / float(_SAMPLE_RATE)


def _subprocess_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def find_ollama_exe() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform == "win32":
        cand = Path.home() / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe"
        if cand.exists():
            return str(cand)
    return None


def list_ollama_models(timeout: float = 2.0) -> list[str]:
    try:
        r = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=timeout)
        if r.status_code == 200:
            models = r.json().get("models") or []
            return [str(m.get("name")) for m in models if m.get("name")]
    except Exception:
        pass
    return []


def ensure_ollama_running(logger: Callable[[str], None] = print) -> tuple[bool, str]:
    """Ensure local Ollama server is reachable and return ``(ok, chosen_model)``."""
    models = list_ollama_models(timeout=1.5)
    if not models:
        exe = find_ollama_exe()
        if not exe:
            return False, ""
        try:
            subprocess.Popen(
                [exe, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_subprocess_flags(),
            )
            for _ in range(16):
                time.sleep(0.4)
                models = list_ollama_models(timeout=1.2)
                if models:
                    break
        except Exception as e:
            logger(f"[Ollama] Could not start server: {e}")
            return False, ""

    if not models:
        return False, ""

    preferred = os.environ.get("PAI_OLLAMA_MODEL", "").strip()
    if preferred and preferred in models:
        return True, preferred
    for cand in models:
        if cand.startswith("llama3"):
            return True, cand
    return True, models[0]


_SAPI_DICTATION_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = $null
foreach ($c in @("en-US", "en-IN", "en-GB")) {
    try {
        $ci = New-Object System.Globalization.CultureInfo($c)
        $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($ci)
        break
    } catch {}
}
if ($null -eq $rec) {
    $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine
}
$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
Write-Output "READY"
[Console]::Out.Flush()

while (($line = [Console]::In.ReadLine()) -ne $null) {
    $line = $line.Trim()
    if (-not $line) { continue }
    if ($line -eq "QUIT") { break }
    try {
        $bytes = [Convert]::FromBase64String($line)
        $ms = New-Object System.IO.MemoryStream(, $bytes)
        $rec.SetInputToWaveStream($ms)
        $res = $rec.Recognize()
        $rec.SetInputToNull()
        $ms.Dispose()
        if ($res -and $res.Text) {
            @{ ok = $true; text = $res.Text } | ConvertTo-Json -Compress
        } else {
            @{ ok = $false; text = "" } | ConvertTo-Json -Compress
        }
    } catch {
        @{ ok = $false; text = ""; error = $_.Exception.Message } | ConvertTo-Json -Compress
    }
    [Console]::Out.Flush()
}
$rec.Dispose()
"""

_SAPI_TTS_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$synth.Rate = 1
$synth.Volume = 100
Write-Output "READY"
[Console]::Out.Flush()

while (($line = [Console]::In.ReadLine()) -ne $null) {
    $line = $line.Trim()
    if (-not $line) { continue }
    if ($line -eq "QUIT") { break }
    try {
        $text = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line))
        $ms = New-Object System.IO.MemoryStream
        $fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
        $synth.SetOutputToAudioStream($ms, $fmt)
        $synth.Speak($text)
        $synth.SetOutputToNull()
        $bytes = $ms.ToArray()
        $ms.Dispose()
        @{ ok = $true; pcm_b64 = [Convert]::ToBase64String($bytes) } | ConvertTo-Json -Compress
    } catch {
        @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
    }
    [Console]::Out.Flush()
}
$synth.Dispose()
"""


class _PersistentPSWorker:
    def __init__(self, script: str):
        self._script = script
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._ready = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._ready:
                return True
            self._stop_locked()
            try:
                enc = base64.b64encode(self._script.encode("utf-16-le")).decode("ascii")
                self._proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_subprocess_flags(),
                )
                ready = self._proc.stdout.readline().strip() if self._proc.stdout else ""
                if ready == "READY":
                    self._ready = True
                    return True
                self._stop_locked()
                return False
            except Exception:
                self._stop_locked()
                return False

    def call(self, payload_b64: str) -> dict | None:
        if not self._ready and not self.start():
            return None
        with self._lock:
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(payload_b64 + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline().strip()
                return json.loads(line) if line else None
            except Exception:
                self._stop_locked()
                return None

    def _stop_locked(self) -> None:
        self._ready = False
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.write("QUIT\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()


_HTTP_SESSION = requests.Session()


def _pcm16_to_wav_b64(pcm: np.ndarray, sr: int = _SAMPLE_RATE) -> str:
    arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(arr.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


_TOOL_TAG_RE = re.compile(r"\[TOOL_CALL\](.*?)\[/TOOL_CALL\]", re.DOTALL | re.IGNORECASE)
_SENT_SPLIT_RE = re.compile(r"(.+?(?:[.!?]+(?:\s+|$)|\n+))", re.DOTALL)
_CLAUSE_SPLIT_RE = re.compile(r"(.{24,}?[,:;—–]+(?:\s+|$))", re.DOTALL)


class OllamaOfflineEngine:
    """Offline voice + text chat + local tool execution via Ollama + SAPI STT/TTS."""

    def __init__(
        self,
        ui,
        is_awake_fn: Callable[[], bool],
        is_wake_enabled_fn: Callable[[], bool],
        wake_feed_fn: Callable[[np.ndarray], None],
        system_prompt_fn: Callable[[], str],
        input_device_idx_fn: Callable[[], int | None],
        output_device_idx_fn: Callable[[], int | None],
        on_speech_activity_fn: Callable[[], None] | None = None,
        execute_tool_fn: Callable[[str, dict], str] | None = None,
        on_standby_fn: Callable[[], None] | None = None,
    ):
        self.ui = ui
        self._is_awake = is_awake_fn
        self._is_wake_enabled = is_wake_enabled_fn
        self._wake_feed = wake_feed_fn
        self._sys_prompt_fn = system_prompt_fn
        self._in_dev_fn = input_device_idx_fn
        self._out_dev_fn = output_device_idx_fn
        self._on_speech_activity = on_speech_activity_fn or (lambda: None)
        self._exec_tool = execute_tool_fn
        self._on_standby = on_standby_fn

        self._active = False
        self._model = ""
        self._history: deque[dict[str, str]] = deque(maxlen=16)
        self._turn_lock = threading.Lock()
        self._speak_stop = threading.Event()
        self._speaking = False

        self._stt = _PersistentPSWorker(_SAPI_DICTATION_PS)
        self._tts = _PersistentPSWorker(_SAPI_TTS_PS)
        self._cognition = None
        self._security_mode_fn: Callable[[], str] = lambda: "creator"

        self._mic_stream = None
        self._mic_q: queue.Queue = queue.Queue(maxsize=256)
        self._mic_thread: threading.Thread | None = None
        self._noise_rms = 0.005
        self._speech_active = False
        self._speech_frames: list[np.ndarray] = []
        self._voiced_secs = 0.0
        self._silence_secs = 0.0
        self._preroll: deque[np.ndarray] = deque(maxlen=25)

    @property
    def active(self) -> bool:
        return self._active

    def set_cognition_hook(self, cognition, security_mode_fn: Callable[[], str] | None = None) -> None:
        self._cognition = cognition
        if security_mode_fn is not None:
            self._security_mode_fn = security_mode_fn

    @property
    def model(self) -> str:
        return self._model

    def recent_context_note(self) -> str:
        if not self._history:
            return ""
        lines = [f"{m['role']}: {m['content'][:160]}" for m in list(self._history)[-6:]]
        return "[RECENT OFFLINE CONVERSATION]\n" + "\n".join(lines) + "\n\n"

    def start(self) -> tuple[bool, str]:
        if self._active:
            return True, self._model
        ok, model = ensure_ollama_running()
        if not ok:
            return False, ""
        self._model = model
        self._active = True
        self._speak_stop.clear()
        self._tts.start()
        if not (self._is_wake_enabled() and not self._is_awake()):
            self._stt.start()
        self._start_mic()
        threading.Thread(target=self._warmup_model, args=(model,), daemon=True, name="OllamaWarmup").start()
        return True, model

    def _warmup_model(self, model: str) -> None:
        try:
            _HTTP_SESSION.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "."}],
                    "keep_alive": "10m",
                    "stream": False,
                    "options": {"num_predict": 1},
                },
                timeout=20,
            )
        except Exception:
            pass

    def stop(self) -> None:
        self._active = False
        self._speak_stop.set()
        try:
            self._mic_q.put_nowait(None)
        except Exception:
            pass
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception:
                pass
            self._mic_stream = None
        self._stt.stop()
        self._tts.stop()
        if self._model:
            try:
                _HTTP_SESSION.post(
                    f"{OLLAMA_BASE_URL}/api/generate",
                    json={"model": self._model, "prompt": "", "keep_alive": "30s", "stream": False},
                    timeout=2,
                )
            except Exception:
                pass

    def interrupt(self) -> None:
        self._speak_stop.set()
        try:
            sd.stop()
        except Exception:
            pass
        self._speaking = False

    def _start_mic(self) -> None:
        try:
            dev = self._in_dev_fn()
            self._mic_stream = sd.InputStream(
                samplerate=_SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=1024,
                device=dev,
                callback=self._mic_cb,
            )
            self._mic_stream.start()
            self._mic_thread = threading.Thread(target=self._mic_loop, daemon=True, name="OfflineMicLoop")
            self._mic_thread.start()
        except Exception as e:
            print(f"[Ollama] Mic fallback disabled: {e}")

    def _mic_cb(self, indata, frames, time_info, status) -> None:
        if not self._active:
            return
        if self._is_wake_enabled() and not self._is_awake():
            if not self.ui.muted:
                try:
                    x = np.asarray(indata, dtype=np.float32).reshape(-1) / 32768.0
                    rms = float(np.sqrt(np.mean(x * x) + 1e-12)) if x.size else 0.0
                    self.ui.set_audio_level(min(0.45, rms * 5.0) if rms > 0.0018 else 0.0)
                except Exception:
                    pass
                self._wake_feed(indata)
            return
        if self.ui.muted or self._speaking:
            return
        try:
            self._mic_q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def _mic_loop(self) -> None:
        while self._active:
            try:
                blk = self._mic_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if blk is None or not self._active:
                break
            arr = np.asarray(blk, dtype=np.int16).reshape(-1)
            for i in range(0, len(arr) - _SUBFRAME_SAMPLES + 1, _SUBFRAME_SAMPLES):
                sub = arr[i : i + _SUBFRAME_SAMPLES]
                self._process_subframe(sub)

    def _process_subframe(self, sub: np.ndarray) -> None:
        f = sub.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(f * f) + 1e-12))
        if not self._speaking and not self.ui.muted:
            self.ui.set_audio_level(min(1.0, rms * 8.0))

        if not self._speech_active:
            if rms < self._noise_rms:
                self._noise_rms = 0.85 * self._noise_rms + 0.15 * max(0.0008, rms)
            elif rms < min(0.016, self._noise_rms * 2.0 + 0.004):
                self._noise_rms = 0.96 * self._noise_rms + 0.04 * rms

        thresh = max(0.0050, min(0.024, self._noise_rms * 2.25))
        if rms >= thresh:
            if not self._speech_active:
                self._speech_active = True
                self._speech_frames = list(self._preroll)
                self._voiced_secs = 0.0
                self._silence_secs = 0.0
            self._speech_frames.append(sub.copy())
            self._voiced_secs += _SUBFRAME_SECS
            self._silence_secs = 0.0
        elif self._speech_active:
            self._speech_frames.append(sub.copy())
            self._silence_secs += _SUBFRAME_SECS
            total = len(self._speech_frames) * _SUBFRAME_SECS
            if self._silence_secs >= 0.32 or total >= 7.0:
                frames = self._speech_frames
                v_secs = self._voiced_secs
                self._speech_frames = []
                self._speech_active = False
                self._voiced_secs = 0.0
                self._silence_secs = 0.0
                if v_secs >= 0.25 and frames:
                    audio = np.concatenate(frames)
                    threading.Thread(
                        target=self._transcribe_and_reply, args=(audio,),
                        daemon=True, name="OfflineSTT"
                    ).start()
        else:
            self._preroll.append(sub.copy())

    def _transcribe_and_reply(self, audio_i16: np.ndarray) -> None:
        if not self._active or self._speaking:
            return
        res = self._stt.call(_pcm16_to_wav_b64(audio_i16))
        text = str((res or {}).get("text") or "").strip()
        if not text:
            return
        self._on_speech_activity()
        self.ui.write_log(f"You: {text}")
        self.handle_user_text(text)

    def _raw_ollama(self, messages: list[dict[str, str]]) -> str:
        r = _HTTP_SESSION.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json={
                "model": self._model,
                "messages": messages,
                "stream": False,
                "keep_alive": "10m",
                "options": {"temperature": 0.65, "num_predict": 220},
            },
            timeout=60,
        )
        r.raise_for_status()
        return str((r.json().get("message") or {}).get("content") or "").strip()

    def _stream_ollama(self, messages: list[dict[str, str]], on_chunk: Callable[[str], None] | None = None) -> str:
        """Stream Ollama tokens live, invoking ``on_chunk`` on completed clauses/sentences."""
        parts: list[str] = []
        buf = ""
        in_tool = False
        first_chunk_pending = True
        with _HTTP_SESSION.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json={
                "model": self._model,
                "messages": messages,
                "stream": True,
                "keep_alive": "10m",
                "options": {"temperature": 0.65, "num_predict": 220},
            },
            stream=True,
            timeout=60,
        ) as rs:
            rs.raise_for_status()
            for raw_line in rs.iter_lines():
                if not raw_line:
                    continue
                obj = json.loads(raw_line)
                tok = str((obj.get("message") or {}).get("content") or "")
                if not tok:
                    continue
                parts.append(tok)
                if on_chunk is not None:
                    buf += tok
                    if "[TOOL_CALL" in buf.upper():
                        in_tool = True
                    if not in_tool:
                        while True:
                            m = _SENT_SPLIT_RE.match(buf)
                            if not m and first_chunk_pending:
                                m = _CLAUSE_SPLIT_RE.match(buf)
                            if not m:
                                break
                            seg = m.group(1).strip()
                            buf = buf[m.end():]
                            if seg:
                                first_chunk_pending = False
                                on_chunk(seg)
            tail = buf.strip()
            if on_chunk is not None and not in_tool and tail:
                on_chunk(tail)
        return "".join(parts).strip()

    def _build_messages(self, user_text: str) -> list[dict[str, str]]:
        if not self._model:
            ok, model = ensure_ollama_running()
            if not ok:
                raise RuntimeError("Offline Ollama server is not running.")
            self._model = model

        tool_guide = ""
        if self._exec_tool is not None:
            tool_guide = (
                "\n[LOCAL OFFLINE TOOLS]\n"
                "To execute a local action directly on the PC while offline, emit EXACTLY:\n"
                '[TOOL_CALL]{"name": "<tool>", "args": {...}}[/TOOL_CALL]\n'
                "Available tools offline:\n"
                "- file_controller: {action: 'create_file'|'create_folder'|'list'|'read'|'write'|'open_explorer'|'recent', path:'projects'|..., name, content}\n"
                "- open_app: {app_name}\n"
                "- holo_studio: {action:'generate'|'open'|'transform'|'gestures'|'close', prompt, zoom, separation, enabled}\n"
                "- video_player: {action:'play'|'stop'|'mute'|'unmute', source}\n"
                "- desktop_control: {action:'open_explorer'|'organize'|'list'|'stats', path}\n"
                "- computer_control / computer_settings / recall_memory / save_memory\n"
                "If answering directly without a tool, write plain conversational text.\n"
            )

        sys_prompt = self._sys_prompt_fn() + tool_guide
        messages: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]
        messages.extend(self._history)
        messages.append({"role": "user", "content": user_text})
        return messages

    def chat(self, user_text: str, stream_speak_fn: Callable[[str], None] | None = None) -> str:
        """Query local Ollama /api/chat and run optional local [TOOL_CALL] dispatches."""
        try:
            messages = self._build_messages(user_text)
        except RuntimeError as e:
            return str(e)

        reply = self._stream_ollama(messages, on_chunk=stream_speak_fn)

        # Dispatch at most 1 local tool call per turn so offline actions actually execute
        m = _TOOL_TAG_RE.search(reply)
        if m and self._exec_tool is not None:
            try:
                call_obj = json.loads(m.group(1).strip())
                t_name = str(call_obj.get("name") or "").strip()
                t_args = call_obj.get("args") if isinstance(call_obj.get("args"), dict) else {}
                if t_name:
                    tool_out = self._exec_tool(t_name, t_args)
                    messages.append({"role": "assistant", "content": reply})
                    messages.append({
                        "role": "user",
                        "content": f"[TOOL_RESULT for {t_name}]: {tool_out}\nReply concisely using only verified facts from this result.",
                    })
                    reply = self._stream_ollama(messages, on_chunk=stream_speak_fn)
            except Exception as e:
                reply = f"Local tool dispatch error: {e}"

        reply = _TOOL_TAG_RE.sub("", reply).strip()
        if reply:
            self._history.append({"role": "user", "content": user_text})
            self._history.append({"role": "assistant", "content": reply})
            if self._cognition is not None:
                try:
                    sec_mode = str(self._security_mode_fn() or "creator")
                    self._cognition.record_turn("user", user_text, security_mode=sec_mode)
                    self._cognition.record_turn("assistant", reply, security_mode=sec_mode)
                except Exception:
                    pass
        return reply

    def handle_user_text(self, text: str) -> None:
        if not self._active or not text.strip():
            return
        if is_standby_phrase(text) and self._on_standby is not None:
            self.interrupt()
            self._on_standby()
            return
        with self._turn_lock:
            from core.latency_tracker import get_latency_tracker
            t_start = time.perf_counter()
            self.ui.set_state("THINKING")
            self.ui.set_emotion("focused", 0.8, "offline thinking")
            self._speak_stop.clear()
            tts_q: queue.Queue[str | None] = queue.Queue()
            first_audio_logged = [False]

            def _enqueue_seg(seg: str) -> None:
                if not self._speak_stop.is_set():
                    tts_q.put(seg)

            def _play_worker() -> None:
                self._speaking = True
                self.ui.set_state("SPEAKING")
                stream = None
                sr = 24000
                hop = 480
                try:
                    out_dev = self._out_dev_fn()
                    while not self._speak_stop.is_set() and self._active:
                        seg = tts_q.get()
                        if seg is None:
                            break
                        b64 = base64.b64encode(seg.encode("utf-8")).decode("ascii")
                        res = self._tts.call(b64)
                        pcm_b64 = (res or {}).get("pcm_b64")
                        if not pcm_b64:
                            continue
                        pcm = np.frombuffer(base64.b64decode(pcm_b64), dtype=np.int16)
                        if pcm.size == 0 or self._speak_stop.is_set():
                            continue
                        if stream is None:
                            stream = sd.OutputStream(samplerate=sr, channels=1, dtype="int16", device=out_dev)
                            stream.start()
                        if not first_audio_logged[0]:
                            first_audio_logged[0] = True
                            get_latency_tracker().record("offline_ttfa_ms", (time.perf_counter() - t_start) * 1000.0)
                        for i in range(0, pcm.size, hop):
                            if self._speak_stop.is_set() or not self._active:
                                break
                            chunk = pcm[i : i + hop]
                            rms = float(np.sqrt(np.mean((chunk.astype(np.float32) / 32768.0) ** 2)))
                            self.ui.set_audio_level(min(1.0, rms * 3.8))
                            stream.write(chunk.reshape(-1, 1))
                except Exception as e:
                    print(f"[Ollama] Streaming TTS error: {e}")
                finally:
                    if stream is not None:
                        try:
                            stream.stop()
                            stream.close()
                        except Exception:
                            pass
                    self._speaking = False
                    self.ui.set_audio_level(0.0)
                    if self._active:
                        self.ui.set_state(
                            "SLEEPING" if (self._is_wake_enabled() and not self._is_awake())
                            else ("MUTED" if self.ui.muted else "LISTENING")
                        )

            play_th = threading.Thread(target=_play_worker, daemon=True, name="OfflineStreamTTS")
            play_th.start()
            try:
                reply = self.chat(text, stream_speak_fn=_enqueue_seg)
            except Exception as e:
                reply = f"Local Ollama error: {e}"
                _enqueue_seg(reply)
            finally:
                tts_q.put(None)

            if reply:
                emo, inten = infer_emotion_from_text(reply)
                if emo != "calm":
                    self.ui.set_emotion(emo, inten, "offline speech")
                self.ui.write_log(f"PAI (Offline): {reply}")
            play_th.join(timeout=45.0)

    def speak_text(self, text: str) -> None:
        """Synthesize offline speech via Windows SAPI and play cleanly."""
        if not text.strip():
            return
        self._speak_stop.clear()
        self._speaking = True
        self.ui.set_state("SPEAKING")
        try:
            b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            res = self._tts.call(b64)
            pcm_b64 = (res or {}).get("pcm_b64")
            if not pcm_b64:
                return
            pcm = np.frombuffer(base64.b64decode(pcm_b64), dtype=np.int16)
            if pcm.size == 0 or self._speak_stop.is_set():
                return
            out_dev = self._out_dev_fn()
            sr = 24000
            hop = 480
            with sd.OutputStream(samplerate=sr, channels=1, dtype="int16", device=out_dev) as stream:
                for i in range(0, pcm.size, hop):
                    if self._speak_stop.is_set() or not self._active:
                        break
                    chunk = pcm[i : i + hop]
                    rms = float(np.sqrt(np.mean((chunk.astype(np.float32) / 32768.0) ** 2)))
                    self.ui.set_audio_level(min(1.0, rms * 3.8))
                    stream.write(chunk.reshape(-1, 1))
        except Exception as e:
            print(f"[Ollama] TTS playback error: {e}")
        finally:
            self._speaking = False
            self.ui.set_audio_level(0.0)
            if self._active:
                self.ui.set_state("SLEEPING" if (self._is_wake_enabled() and not self._is_awake())
                                  else ("MUTED" if self.ui.muted else "LISTENING"))
