"""Zero-cost Android ADB + Bluetooth HFP bridge for live phone calls."""
from __future__ import annotations

from abc import ABC, abstractmethod
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import wave
from typing import Any

import numpy as np

_CNW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def find_adb_exe() -> str | None:
    found = shutil.which("adb")
    if found:
        return found
    cands = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "PAI" / "platform-tools" / "adb.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk" / "platform-tools" / "adb.exe",
    ]
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def sanitize_phone_number(raw: str) -> str:
    cleaned = re.sub(r"[\s\-()]", "", (raw or "").strip())
    if not cleaned:
        return ""
    if not re.match(r"^\+?\d{6,16}$", cleaned):
        return ""
    return cleaned


def list_adb_devices() -> list[dict[str, str]]:
    adb = find_adb_exe()
    if not adb:
        return []
    try:
        res = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, timeout=6, **_CNW)
        if res.returncode != 0:
            return []
        devices: list[dict[str, str]] = []
        for line in res.stdout.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            model = ""
            for p in parts[2:]:
                if p.startswith("model:"):
                    model = p.split(":", 1)[1]
            devices.append({"serial": serial, "state": state, "model": model})
        return devices
    except Exception:
        return []


def list_bluetooth_hfp_endpoints() -> dict[str, Any]:
    """Inspect Windows Hands-Free Profile (bthhfenum.sys) audio capture/render devices."""
    inputs: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []
    try:
        import sounddevice as sd
        for idx, dev in enumerate(sd.query_devices()):
            name = str(dev.get("name") or "")
            low = name.lower()
            is_hfp = ("hands-free" in low) or ("bthhfenum" in low) or ("hfp" in low)
            if not is_hfp:
                continue
            rec = {"index": idx, "name": name, "sr": int(dev.get("default_samplerate") or 16000)}
            if int(dev.get("max_input_channels") or 0) > 0:
                inputs.append(rec)
            if int(dev.get("max_output_channels") or 0) > 0:
                outputs.append(rec)
    except Exception:
        pass
    return {"inputs": inputs, "outputs": outputs}


def preflight_hardware_check() -> dict[str, Any]:
    """Honest preflight verification for zero-cost Android ADB + Bluetooth HFP calling."""
    adb = find_adb_exe()
    devices = list_adb_devices()
    authorized = [d for d in devices if d.get("state") == "device"]
    hfp = list_bluetooth_hfp_endpoints()

    missing: list[str] = []
    setup_steps: list[str] = []
    if not adb:
        missing.append("adb.exe not found")
        setup_steps.append("Install Android SDK platform-tools locally into %LOCALAPPDATA%\\PAI\\platform-tools.")
    if not authorized:
        if devices:
            missing.append(f"Android device present but state={[d['state'] for d in devices]}")
            setup_steps.append("Accept the RSA USB/Wi-Fi Debugging prompt on your Android phone screen.")
        else:
            missing.append("No Android phone connected via USB or Wi-Fi ADB")
            setup_steps.append("Connect your Android phone (USB Debugging ON) or run `adb connect <phone_ip>:5555`.")
    if not (hfp["inputs"] and hfp["outputs"]):
        missing.append("No paired Bluetooth Hands-Free (HFP) bidirectional audio endpoint active")
        setup_steps.append("Pair your Android phone with Windows Bluetooth so phone call audio routes over HFP.")

    return {
        "ready": bool(adb and authorized and hfp["inputs"] and hfp["outputs"]),
        "adb_path": adb or "",
        "adb_devices": devices,
        "authorized_devices": authorized,
        "hfp_inputs": hfp["inputs"],
        "hfp_outputs": hfp["outputs"],
        "missing": missing,
        "setup_steps": setup_steps,
    }


def pcm16_to_wav_bytes(pcm: np.ndarray, sr: int = 16000) -> bytes:
    arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(arr.tobytes())
    return buf.getvalue()


class CallTransport(ABC):
    """Abstract bidirectional call transport so Android HFP and test harnesses share one FSM."""

    name: str = "abstract"

    @abstractmethod
    def dial(self, phone_number: str) -> tuple[bool, str]:
        ...

    @abstractmethod
    def wait_for_answer(self, timeout_s: float = 25.0) -> tuple[bool, str]:
        ...

    @abstractmethod
    def speak(self, text: str, language: str = "English") -> None:
        ...

    @abstractmethod
    def listen(self, timeout_s: float = 9.0) -> tuple[bytes, int]:
        ...

    @abstractmethod
    def hangup(self) -> None:
        ...


_EDGE_VOICE_BY_LANG = {
    "english": "en-US-GuyNeural",
    "hindi": "hi-IN-MadhurNeural",
    "bengali": "bn-IN-BashkarNeural",
    "spanish": "es-ES-AlvaroNeural",
    "french": "fr-FR-HenriNeural",
    "german": "de-DE-ConradNeural",
    "turkish": "tr-TR-AhmetNeural",
    "arabic": "ar-SA-HamedNeural",
    "japanese": "ja-JP-KeitaNeural",
    "portuguese": "pt-BR-AntonioNeural",
    "italian": "it-IT-DiegoNeural",
    "korean": "ko-KR-InJoonNeural",
    "russian": "ru-RU-DmitryNeural",
    "tamil": "ta-IN-ValluvarNeural",
    "telugu": "te-IN-MohanNeural",
}


async def _synth_edge_tts_mp3(text: str, voice: str) -> bytes:
    import edge_tts
    comm = edge_tts.Communicate(text, voice=voice)
    chunks = bytearray()
    async for chunk in comm.stream():
        if chunk.get("type") == "audio":
            chunks.extend(chunk["data"])
    return bytes(chunks)


class AndroidHFPTransport(CallTransport):
    """Places calls via ADB cellular dialer and bridges audio through Windows HFP."""

    name = "android_adb_hfp"

    def __init__(self, serial: str = "", input_dev: int | None = None, output_dev: int | None = None):
        self._adb = find_adb_exe() or ""
        self._serial = serial
        self._in_dev = input_dev
        self._out_dev = output_dev
        self._active = False

    def _adb_cmd(self, *args: str, timeout: float = 8.0) -> subprocess.CompletedProcess:
        if not self._adb:
            raise RuntimeError("adb.exe is not installed.")
        cmd = [self._adb]
        if self._serial:
            cmd.extend(["-s", self._serial])
        cmd.extend(args)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **_CNW)

    def _call_state(self) -> int:
        """0 = IDLE, 1 = RINGING, 2 = OFFHOOK (connected/active dial)."""
        try:
            res = self._adb_cmd("shell", "dumpsys", "telephony.registry", timeout=4.0)
            m = re.search(r"mCallState=(\d)", res.stdout or "")
            return int(m.group(1)) if m else 0
        except Exception:
            return 0

    def dial(self, phone_number: str) -> tuple[bool, str]:
        clean = sanitize_phone_number(phone_number)
        if not clean:
            return False, f"Invalid phone number: {phone_number!r}"
        chk = preflight_hardware_check()
        if not chk["ready"]:
            return False, "Call hardware not ready: " + "; ".join(chk["missing"])
        if not self._serial and chk["authorized_devices"]:
            self._serial = chk["authorized_devices"][0]["serial"]
        if self._in_dev is None and chk["hfp_inputs"]:
            self._in_dev = chk["hfp_inputs"][0]["index"]
        if self._out_dev is None and chk["hfp_outputs"]:
            self._out_dev = chk["hfp_outputs"][0]["index"]

        res = self._adb_cmd(
            "shell", "am", "start", "-a", "android.intent.action.CALL", "-d", f"tel:{clean}"
        )
        if res.returncode != 0:
            return False, f"ADB dial failed: {(res.stderr or res.stdout).strip()}"
        self._active = True
        return True, f"Dialing {clean} via Android device {self._serial}"

    def wait_for_answer(self, timeout_s: float = 25.0) -> tuple[bool, str]:
        deadline = time.monotonic() + max(3.0, timeout_s)
        saw_offhook = False
        while time.monotonic() < deadline and self._active:
            st = self._call_state()
            if st == 2:
                if not saw_offhook:
                    saw_offhook = True
                    # Give carrier ringback a beat; carrier enters OFFHOOK when dialing too.
                    time.sleep(2.5)
                    if self._call_state() == 2:
                        return True, "Call off-hook on Android device."
            time.sleep(0.5)
        return False, "Timed out waiting for call connection."

    def speak(self, text: str, language: str = "English") -> None:
        if not (text or "").strip():
            return
        import sounddevice as sd
        lang_key = (language or "english").strip().lower()
        voice = _EDGE_VOICE_BY_LANG.get(lang_key, "en-US-GuyNeural")
        try:
            import asyncio
            mp3 = asyncio.run(_synth_edge_tts_mp3(text, voice))
            if mp3:
                from pydub import AudioSegment
                seg = AudioSegment.from_file(io.BytesIO(mp3), format="mp3").set_channels(1).set_frame_rate(16000)
                pcm = np.array(seg.get_array_of_samples(), dtype=np.int16)
                sd.play(pcm, samplerate=16000, device=self._out_dev)
                sd.wait()
                return
        except Exception:
            pass
        # Offline fallback: Windows SAPI into chosen output device
        try:
            import base64
            from core.ollama_offline import _PersistentPSWorker, _SAPI_TTS_PS
            w = _PersistentPSWorker(_SAPI_TTS_PS)
            if w.start():
                res = w.call(base64.b64encode(text.encode("utf-8")).decode("ascii"))
                w.stop()
                b64 = (res or {}).get("pcm_b64")
                if b64:
                    pcm = np.frombuffer(base64.b64decode(b64), dtype=np.int16)
                    sd.play(pcm, samplerate=24000, device=self._out_dev)
                    sd.wait()
        except Exception as e:
            print(f"[Telephony] TTS playback error: {e}")

    def listen(self, timeout_s: float = 9.0) -> tuple[bytes, int]:
        import sounddevice as sd
        sr = 16000
        blk = 320  # 20 ms frames
        frames: list[np.ndarray] = []
        voiced = 0
        silence = 0
        started = False
        max_blocks = int(timeout_s * sr / blk)
        try:
            with sd.InputStream(samplerate=sr, channels=1, dtype="int16", blocksize=blk, device=self._in_dev) as st:
                for _ in range(max_blocks):
                    if not self._active:
                        break
                    data, _ = st.read(blk)
                    arr = data[:, 0].copy()
                    rms = float(np.sqrt(np.mean((arr.astype(np.float32) / 32768.0) ** 2)))
                    if rms > 0.012:
                        started = True
                        voiced += 1
                        silence = 0
                        frames.append(arr)
                    elif started:
                        frames.append(arr)
                        silence += 1
                        if silence >= 30 and voiced >= 6:  # ~600 ms trailing pause
                            break
        except Exception as e:
            print(f"[Telephony] HFP capture error: {e}")
        if not frames or voiced < 4:
            return b"", sr
        return pcm16_to_wav_bytes(np.concatenate(frames), sr=sr), sr

    def hangup(self) -> None:
        self._active = False
        try:
            self._adb_cmd("shell", "input", "keyevent", "KEYCODE_ENDCALL", timeout=4.0)
        except Exception:
            pass
