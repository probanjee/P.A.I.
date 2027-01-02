"""Shared zero-cost telephony audio utilities (TTS, G.711 u-law, resampling, VAD, config)."""
from __future__ import annotations

import asyncio
import base64
import io
import json
from pathlib import Path
import queue
import re
import sys
import wave
from typing import Any, Callable

import numpy as np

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


def _pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


def _api_keys_path() -> Path:
    return _pai_root() / "config" / "api_keys.json"


def load_telephony_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load local non-cloud telephony config from ``config/api_keys.json['telephony']``."""
    p = config_path or _api_keys_path()
    defaults: dict[str, Any] = {
        "default_transport": "auto",
        "sip_server": "sip.linphone.org",
        "sip_port": 5060,
        "sip_transport": "udp",
        "sip_domain": "sip.linphone.org",
        "sip_username": "",
        "sip_password": "",
        "sip_default_target": "",
        "sip_register": True,
        "ntfy_topic": "",
        "ntfy_server": "https://ntfy.sh",
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "ws_public_url": "",
    }
    if not p.exists():
        return defaults
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        tel = raw.get("telephony") or {}
        if isinstance(tel, dict):
            defaults.update({k: v for k, v in tel.items() if v is not None})
    except Exception:
        pass
    return defaults


def save_telephony_config(updates: dict[str, Any], config_path: Path | None = None) -> dict[str, Any]:
    """Persist local telephony settings without touching API keys or other sections."""
    p = config_path or _api_keys_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    root: dict[str, Any] = {}
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                root = loaded
        except Exception:
            root = {}
    tel = dict(root.get("telephony") or {})
    for k, v in (updates or {}).items():
        if v is not None:
            tel[k] = v
    root["telephony"] = tel
    p.write_text(json.dumps(root, indent=2, ensure_ascii=False), encoding="utf-8")
    return load_telephony_config(p)


def pcm16_to_wav_bytes(pcm: np.ndarray, sr: int = 16000) -> bytes:
    arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(arr.tobytes())
    return buf.getvalue()


def resample_pcm16(pcm: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Linear-interpolated mono int16 resampler (zero external C deps)."""
    arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
    if src_sr == dst_sr or arr.size == 0:
        return arr
    new_len = max(1, int(round(arr.size * (float(dst_sr) / float(src_sr)))))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    out = np.interp(x_new, x_old, arr.astype(np.float32))
    return np.clip(np.round(out), -32768, 32767).astype(np.int16)


# Vectorized ITU-T G.711 u-law codec (Python 3.13-safe without audioop)
_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635


def _build_ulaw_decode_table() -> np.ndarray:
    idx = np.arange(256, dtype=np.int32)
    inv = (~idx) & 0xFF
    sign = (inv & 0x80) != 0
    exponent = (inv >> 4) & 0x07
    mantissa = inv & 0x0F
    mag = (((mantissa << 3) + _ULAW_BIAS) << exponent) - _ULAW_BIAS
    pcm = np.where(sign, -mag, mag)
    return pcm.astype(np.int16)


_ULAW_DECODE_LUT = _build_ulaw_decode_table()


def ulaw_to_pcm16(data: bytes) -> np.ndarray:
    """Decode G.711 u-law (PCMU) bytes into mono int16 samples."""
    if not data:
        return np.zeros(0, dtype=np.int16)
    idx = np.frombuffer(data, dtype=np.uint8)
    return _ULAW_DECODE_LUT[idx]


def pcm16_to_ulaw(pcm: np.ndarray) -> bytes:
    """Encode mono int16 samples into ITU-T G.711 u-law (PCMU) bytes."""
    arr = np.asarray(pcm, dtype=np.int32).reshape(-1)
    if arr.size == 0:
        return b""
    sign = np.where(arr < 0, 0x80, 0x00)
    mag = np.minimum(np.abs(arr), _ULAW_CLIP) + _ULAW_BIAS
    # Highest set bit index in [7..14] since mag >= 132 (> 128) and <= 32767
    exp = np.floor(np.log2(mag.astype(np.float64))).astype(np.int32)
    exp_bits = np.clip(exp - 7, 0, 7)
    mant = (mag >> (exp_bits + 3)) & 0x0F
    ulaw = (~(sign | (exp_bits << 4) | mant)) & 0xFF
    return ulaw.astype(np.uint8).tobytes()


async def _synth_edge_tts_mp3(text: str, voice: str) -> bytes:
    import edge_tts
    comm = edge_tts.Communicate(text, voice=voice)
    chunks = bytearray()
    async for chunk in comm.stream():
        if chunk.get("type") == "audio":
            chunks.extend(chunk["data"])
    return bytes(chunks)


def tts_to_pcm16(text: str, language: str = "English", target_sr: int = 16000) -> tuple[np.ndarray, int]:
    """Synthesize speech cleanly to mono int16 PCM via EdgeTTS+miniaudio or SAPI fallback."""
    clean = (text or "").strip()
    if not clean:
        return np.zeros(0, dtype=np.int16), int(target_sr)

    lang_key = (language or "english").strip().lower()
    voice = _EDGE_VOICE_BY_LANG.get(lang_key, "en-US-GuyNeural")

    try:
        mp3 = asyncio.run(_synth_edge_tts_mp3(clean, voice))
        if mp3:
            try:
                import miniaudio
                dec = miniaudio.decode(
                    mp3,
                    output_format=miniaudio.SampleFormat.SIGNED16,
                    nchannels=1,
                    sample_rate=int(target_sr),
                )
                return np.asarray(dec.samples, dtype=np.int16), int(target_sr)
            except Exception:
                from pydub import AudioSegment
                seg = AudioSegment.from_file(io.BytesIO(mp3), format="mp3").set_channels(1).set_frame_rate(int(target_sr))
                return np.array(seg.get_array_of_samples(), dtype=np.int16), int(target_sr)
    except Exception:
        pass

    # Offline Windows SAPI fallback
    if sys.platform == "win32":
        try:
            from core.ollama_offline import _PersistentPSWorker, _SAPI_TTS_PS
            w = _PersistentPSWorker(_SAPI_TTS_PS)
            if w.start():
                res = w.call(base64.b64encode(clean.encode("utf-8")).decode("ascii"))
                w.stop()
                b64 = (res or {}).get("pcm_b64")
                if b64:
                    pcm = np.frombuffer(base64.b64decode(b64), dtype=np.int16)
                    return resample_pcm16(pcm, 24000, int(target_sr)), int(target_sr)
        except Exception:
            pass

    return np.zeros(0, dtype=np.int16), int(target_sr)


class RmsVadCollector:
    """Reusable 20 ms RMS voice-activity detector with speech onset and pause detection."""

    def __init__(
        self,
        *,
        sr: int = 16000,
        rms_thresh: float = 0.012,
        min_voiced_frames: int = 4,
        silence_frames_stop: int = 30,
    ):
        self.sr = int(sr)
        self.rms_thresh = float(rms_thresh)
        self.min_voiced = int(min_voiced_frames)
        self.silence_stop = int(silence_frames_stop)
        self.frames: list[np.ndarray] = []
        self.voiced = 0
        self.silence = 0
        self.started = False

    def push_chunk(self, pcm: np.ndarray) -> bool:
        """Append mono int16 samples; returns True when utterance ended cleanly."""
        arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
        if arr.size == 0:
            return False
        rms = float(np.sqrt(np.mean((arr.astype(np.float32) / 32768.0) ** 2)))
        if rms > self.rms_thresh:
            self.started = True
            self.voiced += 1
            self.silence = 0
            self.frames.append(arr.copy())
        elif self.started:
            self.frames.append(arr.copy())
            self.silence += 1
            if self.silence >= self.silence_stop and self.voiced >= max(6, self.min_voiced):
                return True
        return False

    def finish_wav(self) -> tuple[bytes, int]:
        if not self.frames or self.voiced < self.min_voiced:
            return b"", self.sr
        return pcm16_to_wav_bytes(np.concatenate(self.frames), sr=self.sr), self.sr


def capture_hfp_utterance(
    *,
    in_dev: int | None,
    is_active_fn: Callable[[], bool],
    timeout_s: float = 9.0,
    sr: int = 16000,
    label: str = "HFP",
) -> tuple[bytes, int]:
    """Capture one utterance from a Bluetooth Hands-Free sounddevice input."""
    import sounddevice as sd
    blk = max(160, int(sr * 0.02))
    vad = RmsVadCollector(sr=sr)
    max_blocks = max(1, int(timeout_s * sr / blk))
    try:
        with sd.InputStream(samplerate=sr, channels=1, dtype="int16", blocksize=blk, device=in_dev) as st:
            for _ in range(max_blocks):
                if not is_active_fn():
                    break
                data, _ = st.read(blk)
                if vad.push_chunk(data[:, 0]):
                    break
    except Exception as e:
        print(f"[Telephony:{label}] Audio capture error: {e}")
    return vad.finish_wav()


def play_tts_to_device(
    text: str,
    *,
    language: str = "English",
    out_dev: int | None = None,
    target_sr: int = 16000,
) -> None:
    """Synthesize speech and play synchronously onto a sounddevice output."""
    pcm, sr = tts_to_pcm16(text, language=language, target_sr=target_sr)
    if pcm.size == 0:
        return
    import sounddevice as sd
    sd.play(pcm, samplerate=sr, device=out_dev)
    sd.wait()


def collect_queue_utterance(
    pcm_queue: queue.Queue[bytes],
    *,
    is_active_fn: Callable[[], bool],
    timeout_s: float = 9.0,
    sr: int = 16000,
) -> tuple[bytes, int]:
    """Collect one speech utterance from a streaming int16 PCM chunk queue."""
    import time
    vad = RmsVadCollector(sr=sr)
    deadline = time.monotonic() + max(1.0, float(timeout_s))
    while time.monotonic() < deadline and is_active_fn():
        rem = max(0.05, min(0.25, deadline - time.monotonic()))
        try:
            raw = pcm_queue.get(timeout=rem)
        except queue.Empty:
            if vad.started and vad.voiced >= vad.min_voiced:
                vad.silence += 5
                if vad.silence >= vad.silence_stop:
                    break
            continue
        if not raw:
            continue
        arr = np.frombuffer(raw, dtype=np.int16)
        if vad.push_chunk(arr):
            break
    return vad.finish_wav()
