"""Holographic New Year countdown & multi-screen firework celebration for P.A.I.

Self-contained module (PyQt6 + Python stdlib, with optional numpy/sounddevice
mixer enhancement when already installed in the host environment) featuring:
  * Real-time SNTP clock calibration + 80 ms sub-second aligned watcher firing
    countdown at 31 Dec 23:59:00 and celebration at 1 Jan 00:00:00 (plus 45 s
    late-start midnight grace window).
  * Per-year JSON marker at ~/.pai/new_year_done.json so restarts never replay.
  * Frameless translucent holographic countdown widget (top-centre primary screen)
    with crisp countdown sound cues starting at <= 10 seconds remaining.
  * 60 FPS QPainter firework celebration across ALL connected screens with
    realistic stereo firecracker/firework launch whistles, booms, crackles,
    and P.A.I.'s voice delivering New Year greetings and wishes.
  * Standalone CLI test modes: ``--test`` and ``--celebrate``.
"""
from __future__ import annotations

import argparse
import array
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta
import io
import json
import math
from pathlib import Path
import platform
import random
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Callable
import wave

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PyQt6.QtWidgets import QApplication, QWidget

# ── Configuration constants ───────────────────────────────────────────────────
COUNTDOWN_START_SECONDS = 60
CELEBRATION_SECONDS = 30
LATE_START_WINDOW_SECONDS = 45
OWNER_NAME = "sir"
WISHES = [
    f"May your year be spent well, {OWNER_NAME}.",
    f"May every build compile on the first try, {OWNER_NAME}.",
    f"Sharp focus, steady health, and clean victories ahead, {OWNER_NAME}.",
    f"365 new chances to architect what others only imagine, {OWNER_NAME}.",
    f"Zero unhandled exceptions and every deadline conquered cleanly, {OWNER_NAME}.",
    f"All core systems nominal — onward to an extraordinary year, {OWNER_NAME}.",
]

_MARKER_PATH = Path.home() / ".pai" / "new_year_done.json"
_CYAN = QColor("#00E5FF")
_GOLD = QColor("#FFD166")
_FIREWORK_PALETTES = (
    (QColor("#00E5FF"), QColor("#8CF7FF"), QColor("#FFFFFF")),  # Holographic Cyan
    (QColor("#FF3D81"), QColor("#FF99C8"), QColor("#FFF0F6")),  # Neon Rose
    (QColor("#FFD166"), QColor("#FFE89E"), QColor("#FFFFFF")),  # Imperial Gold
    (QColor("#7C4DFF"), QColor("#B388FF"), QColor("#F3E5F5")),  # Plasma Violet
    (QColor("#00FFA3"), QColor("#8FFFD9"), QColor("#EFFFF9")),  # Emerald Pulse
    (QColor("#FF6B35"), QColor("#FFB07F"), QColor("#FFF5EB")),  # Solar Amber
)


def _format_wish(template: str) -> str:
    try:
        return str(template).format(owner=OWNER_NAME)
    except Exception:
        return str(template)


def _read_done_year(marker_path: Path | None = None) -> int | None:
    p = marker_path or _MARKER_PATH
    try:
        if not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        yr = data.get("year") if isinstance(data, dict) else None
        return int(yr) if yr is not None else None
    except Exception:
        return None


def _write_done_year(year: int, marker_path: Path | None = None) -> None:
    p = marker_path or _MARKER_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "year": int(year),
            "celebrated_at": datetime.now().isoformat(timespec="seconds"),
        }
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def _target_year_for_moment(now: datetime) -> int:
    """Return the New Year being counted down to or celebrated at *now*."""
    if now.month == 12 and now.day == 31:
        return now.year + 1
    if now.month == 1 and now.day == 1:
        return now.year
    return now.year + 1


# ── Real-Time Network Clock Sync (SNTP over stdlib UDP) ──────────────────────
_NTP_DELTA = 2208988800  # Seconds between 1900-01-01 and 1970-01-01
_NTP_SERVERS = (
    "time.google.com",
    "pool.ntp.org",
    "time.windows.com",
    "time.nist.gov",
)


def _parse_ntp_response(packet: bytes, t1: float, t4: float) -> float | None:
    """Compute clock offset ``real_utc - local_time`` from an NTP server packet."""
    if len(packet) < 48:
        return None
    mode = packet[0] & 0x07
    stratum = packet[1]
    if mode not in (4, 5) or stratum == 0 or stratum > 15:
        return None
    rx_sec, rx_frac = struct.unpack("!II", packet[32:40])
    tx_sec, tx_frac = struct.unpack("!II", packet[40:48])
    if rx_sec == 0 or tx_sec == 0:
        return None
    t2 = (rx_sec - _NTP_DELTA) + (rx_frac / 4294967296.0)
    t3 = (tx_sec - _NTP_DELTA) + (tx_frac / 4294967296.0)
    offset = ((t2 - t1) + (t3 - t4)) * 0.5
    if abs(offset) > 86400.0:
        return None
    return float(offset)


def _query_ntp_offset(host: str, timeout: float = 1.2) -> float | None:
    """Query a single SNTP server without external dependencies."""
    req = b"\x1b" + (b"\x00" * 47)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            t1 = time.time()
            sock.sendto(req, (host, 123))
            pkt, _ = sock.recvfrom(512)
            t4 = time.time()
        return _parse_ntp_response(pkt, t1, t4)
    except Exception:
        return None


class _RealtimeClock:
    """Wall-clock provider calibrated asynchronously via SNTP when online."""

    def __init__(self, auto_sync: bool = True):
        self._lock = threading.Lock()
        self._offset_s = 0.0
        self._synced = False
        self._source = "LOCAL"
        self._syncing = False
        self._last_sync_mono = 0.0
        self._midnight_resync_done_year: int | None = None
        if auto_sync:
            self.sync_async()

    @property
    def synced(self) -> bool:
        with self._lock:
            return self._synced

    @property
    def offset_seconds(self) -> float:
        with self._lock:
            return self._offset_s

    @property
    def status_label(self) -> str:
        with self._lock:
            return f"NTP // {self._source}" if self._synced else "LIVE // LOCAL"

    def now(self) -> datetime:
        with self._lock:
            off = self._offset_s
        return datetime.now() + timedelta(seconds=off)

    def maybe_refresh(self, now: datetime) -> None:
        now_m = time.monotonic()
        with self._lock:
            if self._syncing:
                return
            age = now_m - self._last_sync_mono
        need_pre_midnight = (
            now.month == 12
            and now.day == 31
            and now.hour == 23
            and now.minute == 58
            and self._midnight_resync_done_year != now.year
        )
        if need_pre_midnight:
            self._midnight_resync_done_year = now.year
            self.sync_async()
        elif age > 900.0:
            self.sync_async()

    def sync_async(self) -> None:
        with self._lock:
            if self._syncing:
                return
            self._syncing = True

        def _worker() -> None:
            found_off = None
            found_host = ""
            try:
                for host in _NTP_SERVERS:
                    off = _query_ntp_offset(host, timeout=1.1)
                    if off is not None:
                        found_off = off
                        found_host = host.split(".")[0].upper()
                        break
            finally:
                with self._lock:
                    self._last_sync_mono = time.monotonic()
                    self._syncing = False
                    if found_off is not None:
                        self._offset_s = found_off
                        self._synced = True
                        self._source = found_host or "NTP"

        threading.Thread(target=_worker, daemon=True, name="PAINewYearNTP").start()


# ── PAI Voice Config + Procedural Firecracker/Countdown Stereo Audio Mixer ───
def _read_pai_voice_prefs() -> dict[str, str]:
    """Read non-secret voice & device preferences from PAI config if available."""
    prefs = {"voice_name": "Charon", "assistant_name": "PAI", "output_device": ""}
    try:
        cfg_file = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
        if cfg_file.is_file():
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                prefs["voice_name"] = str(raw.get("voice_name") or "Charon")
                prefs["assistant_name"] = str(raw.get("assistant_name") or "PAI")
                prefs["output_device"] = str(raw.get("output_device") or "")
    except Exception:
        pass
    return prefs


def _resolve_pai_output_device() -> int | None:
    try:
        from memory.config_manager import get_output_device
        from core import audio_devices
        return audio_devices.resolve(get_output_device(), "output")
    except Exception:
        return None


def _prefer_female_voice(voice_name: str) -> bool:
    return voice_name.strip().lower() in {"kore", "aoede", "female", "zira"}


def _pcm_to_wav_bytes(mono_i16_bytes: bytes, sr: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(mono_i16_bytes)
    return buf.getvalue()


def _synth_sapi_batch(phrases: list[str], *, voice_name: str = "Charon") -> dict[str, bytes]:
    """Synthesize spoken greetings to 24 kHz mono int16 PCM in one Windows SAPI call."""
    if platform.system() != "Windows" or not phrases:
        return {}
    prefer_female = _prefer_female_voice(voice_name)
    encoded_list = [base64.b64encode(p.encode("utf-8")).decode("ascii") for p in phrases]
    payload_json = json.dumps(encoded_list)
    want_gender = "Female" if prefer_female else "Male"
    ps = (
        "$ErrorActionPreference='Stop';"
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.Rate = 1; $s.Volume = 100;"
        f"$want = '{want_gender}';"
        "$v = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Gender.ToString() -eq $want } | Select-Object -First 1;"
        "if ($v) { try { $s.SelectVoice($v.VoiceInfo.Name) } catch {} };"
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono);"
        f"$items = ConvertFrom-Json '{payload_json.replace(chr(39), chr(39) * 2)}';"
        "$out = @();"
        "foreach ($b64 in $items) {"
        "  $txt = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64));"
        "  $ms = New-Object System.IO.MemoryStream;"
        "  $s.SetOutputToAudioStream($ms, $fmt);"
        "  $s.Speak($txt);"
        "  $s.SetOutputToNull();"
        "  $out += [Convert]::ToBase64String($ms.ToArray());"
        "  $ms.Dispose();"
        "};"
        "$s.Dispose();"
        "ConvertTo-Json -InputObject $out -Compress"
    )
    try:
        kwargs: dict = {"capture_output": True, "timeout": 18, "text": True}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            **kwargs,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        arr = json.loads(res.stdout.strip())
        if isinstance(arr, str):
            arr = [arr]
        out: dict[str, bytes] = {}
        for phrase, pcm_b64 in zip(phrases, arr):
            if pcm_b64:
                out[phrase] = base64.b64decode(pcm_b64)
        return out
    except Exception:
        return {}


class _NewYearAudio:
    """Real-time stereo audio engine for countdown pips, firecrackers, & PAI voice.

    Uses ``sounddevice`` + ``numpy`` (already installed in PAI) for lag-free
    multi-voice stereo mixing with automatic ducking beneath speech. Falls back
    cleanly to Python stdlib ``winsound`` on Windows if audio packages are absent.
    """

    SR = 44100
    MAX_VOICES = 20

    def __init__(self, *, muted_fn: Callable[[], bool] | None = None, enabled: bool = True):
        self._muted_fn = muted_fn or (lambda: False)
        self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._voices: list[list] = []  # [np.ndarray(N,2), cursor, gain, is_voice]
        self._stream = None
        self._stop_ev = threading.Event()
        self._duck_level = 1.0
        self._duck_until_mono = 0.0
        self._last_launch_mono = 0.0
        self._last_boom_mono = 0.0
        self._last_crackle_mono = 0.0
        self._bank_built = False
        self._pips: dict[int, object] = {}
        self._launches: list[object] = []
        self._booms: list[object] = []
        self._crackles: list[object] = []
        self._strings: list[object] = []
        self._rng = random.Random(2027)
        self._voice_cache: dict[str, object] = {}
        self._warm_done = threading.Event()
        self._warm_done.set()

        try:
            import numpy as _np
            import sounddevice as _sd
            self._np = _np
            self._sd = _sd
        except Exception:
            self._np = None
            self._sd = None

    def _is_muted(self) -> bool:
        try:
            return (not self._enabled) or bool(self._muted_fn())
        except Exception:
            return True

    def _ensure_bank(self) -> None:
        if self._bank_built or self._np is None:
            return
        with self._lock:
            if self._bank_built:
                return
            np = self._np
            sr = self.SR
            n_rng = np.random.default_rng(20270101)

            def _ma(x: "np.ndarray", k: int) -> "np.ndarray":
                if k <= 1 or len(x) < k:
                    return x
                ker = np.ones(k, dtype=np.float32) / float(k)
                return np.convolve(x, ker, mode="same").astype(np.float32)

            # 1. Countdown ticks (10..1): holographic harmonic pip; 3..1 rise cleanly
            final_freqs = {3: 987.77, 2: 1174.66, 1: 1318.51}
            for s in range(1, 11):
                dur = 0.21 if s <= 3 else 0.14
                t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
                f0 = final_freqs.get(s, 783.99)
                atk = 1.0 - np.exp(-t * 950.0)
                env = atk * np.exp(-t * (16.5 if s <= 3 else 25.0))
                tick_env = atk * np.exp(-t * 240.0)
                mono = env * (
                    0.55 * np.sin(2.0 * np.pi * f0 * t)
                    + 0.24 * np.sin(2.0 * np.pi * (f0 * 2.0) * t)
                    + (0.15 * np.sin(2.0 * np.pi * (f0 * 1.5) * t) if s <= 3 else 0.0)
                ) + 0.18 * tick_env * np.sin(2.0 * np.pi * 2400.0 * t)
                self._pips[s] = (mono * (0.48 if s <= 3 else 0.36)).astype(np.float32)

            # 2. Rocket launch whistles & airy whooshes (4 variants)
            for idx in range(4):
                dur = 0.44 + 0.06 * idx
                t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
                u = t / dur
                env = (np.sin(np.pi * np.clip(u, 0.0, 1.0)) ** 0.85) * np.exp(-t * 2.3)
                raw_n = n_rng.normal(0.0, 1.0, len(t)).astype(np.float32)
                band = _ma(raw_n, 4) - _ma(raw_n, 28)
                sig = 0.22 * band * env
                if idx % 2 == 0:
                    f_start = 1350.0 + idx * 140.0
                    f_curve = f_start + 1350.0 * (u ** 0.7) - 950.0 * (u ** 2.2)
                    f_curve += 42.0 * np.sin(2.0 * np.pi * 17.0 * t)
                    ph = 2.0 * np.pi * np.cumsum(f_curve) / sr
                    w_env = (1.0 - np.exp(-t * 45.0)) * np.exp(-np.maximum(0.0, u - 0.18) * 3.4)
                    air_mod = np.clip(0.76 + 0.24 * _ma(n_rng.normal(0.0, 1.0, len(t)).astype(np.float32), 64), 0.3, 1.2)
                    sig = sig + 0.13 * np.sin(ph) * w_env * air_mod
                self._launches.append((sig * 0.68).astype(np.float32))

            # 3. Aerial shell booms (5 realistic concussive thumps + gunpowder crack + rumble)
            for idx in range(5):
                heavy = (idx % 2 == 0)
                dur = 1.05 if heavy else 0.80
                t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
                f_sub = (34.0 if heavy else 44.0) + (115.0 if heavy else 130.0) * np.exp(-t * 28.0)
                ph_sub = 2.0 * np.pi * np.cumsum(f_sub) / sr
                env_sub = (1.0 - np.exp(-t * 360.0)) * np.exp(-t * (4.6 if heavy else 6.4))
                sub = np.tanh(1.8 * np.sin(ph_sub) * env_sub)

                n_crack = n_rng.normal(0.0, 1.0, len(t)).astype(np.float32)
                crack = (_ma(n_crack, 2) - _ma(n_crack, 14)) * np.exp(-t * 48.0)
                echo_shift = int(sr * (0.022 + 0.008 * idx))
                echo = np.zeros_like(crack)
                if echo_shift < len(t):
                    echo[echo_shift:] = _ma(n_crack[:-echo_shift], 6) * np.exp(-t[:-echo_shift] * 16.0) * 0.42
                rumble = _ma(n_rng.normal(0.0, 1.0, len(t)).astype(np.float32), 75) * np.exp(-t * 2.8) * 1.15
                sig = 0.56 * sub + 0.48 * crack + 0.34 * echo + 0.32 * rumble
                peak = float(np.max(np.abs(sig))) or 1.0
                self._booms.append((sig / peak * 0.86).astype(np.float32))

            # 4. Crisp sparkling crackles (5 stereo banks for chrysanthemum / willow bursts)
            for idx in range(5):
                dur = 0.85 + 0.12 * idx
                n_samp = int(sr * dur)
                buf_lr = np.zeros((n_samp, 2), dtype=np.float32)
                t_local = np.arange(int(sr * 0.026), dtype=np.float32) / sr
                pop_count = 20 + idx * 4
                for p_i in range(pop_count):
                    pos = int(sr * (0.12 + (dur - 0.18) * (p_i / float(pop_count)) + n_rng.uniform(-0.02, 0.03)))
                    if pos < 0 or pos + len(t_local) >= n_samp:
                        continue
                    rate = n_rng.uniform(110.0, 260.0)
                    freq = n_rng.uniform(1500.0, 4400.0)
                    amp = n_rng.uniform(0.32, 0.85) * (1.0 - 0.35 * (p_i / float(pop_count)))
                    snap_n = n_rng.normal(0.0, 1.0, len(t_local)).astype(np.float32)
                    snap = ((1.0 - np.exp(-t_local * 2600.0)) * np.exp(-t_local * rate)) * (
                        0.72 * snap_n + 0.28 * np.sin(2.0 * np.pi * freq * t_local)
                    )
                    w_l = n_rng.uniform(0.35, 1.0)
                    w_r = 1.35 - w_l
                    buf_lr[pos : pos + len(t_local), 0] += snap * amp * w_l
                    buf_lr[pos : pos + len(t_local), 1] += snap * amp * w_r
                self._crackles.append(np.tanh(buf_lr * 0.88).astype(np.float32))

            # 5. Rapid firecracker strings (sharp festive dry snaps for opening/finale!)
            for idx in range(3):
                dur = 0.62 + 0.12 * idx
                n_samp = int(sr * dur)
                buf_lr = np.zeros((n_samp, 2), dtype=np.float32)
                t_snap = np.arange(int(sr * 0.030), dtype=np.float32) / sr
                cursor = int(sr * 0.01)
                while cursor + len(t_snap) < n_samp:
                    snap_n = n_rng.normal(0.0, 1.0, len(t_snap)).astype(np.float32)
                    f_pop = n_rng.uniform(1100.0, 3200.0)
                    env_s = (1.0 - np.exp(-t_snap * 3200.0)) * np.exp(-t_snap * n_rng.uniform(95.0, 185.0))
                    snap = env_s * (0.76 * snap_n + 0.34 * np.sin(2.0 * np.pi * f_pop * t_snap))
                    amp = n_rng.uniform(0.55, 1.0)
                    w_l = n_rng.uniform(0.30, 1.0)
                    w_r = 1.30 - w_l
                    buf_lr[cursor : cursor + len(t_snap), 0] += snap * amp * w_l
                    buf_lr[cursor : cursor + len(t_snap), 1] += snap * amp * w_r
                    cursor += int(sr * n_rng.uniform(0.026, 0.068))
                self._strings.append(np.tanh(buf_lr * 0.92).astype(np.float32))

            self._bank_built = True

    def _ensure_stream(self) -> bool:
        if self._sd is None or self._np is None or self._is_muted():
            return False
        with self._lock:
            if self._stream is not None:
                return True
        self._ensure_bank()
        np = self._np
        sd = self._sd

        def _mixer_cb(outdata, frames, time_info, status):
            if self._stop_ev.is_set() or self._is_muted():
                outdata.fill(0.0)
                return
            mix_sfx = np.zeros((frames, 2), dtype=np.float32)
            mix_v = np.zeros((frames, 2), dtype=np.float32)
            voice_active = False
            with self._lock:
                next_voices: list[list] = []
                for item in self._voices:
                    arr, cur, gain, is_v = item
                    rem = len(arr) - cur
                    if rem <= 0:
                        continue
                    n = min(frames, rem)
                    chunk = arr[cur : cur + n] * gain
                    if is_v:
                        mix_v[:n] += chunk
                        voice_active = True
                    else:
                        mix_sfx[:n] += chunk
                    if cur + n < len(arr):
                        item[1] = cur + n
                        next_voices.append(item)
                self._voices = next_voices

            duck_target = 0.36 if (voice_active or time.monotonic() < self._duck_until_mono) else 1.0
            step = 0.14 if duck_target < self._duck_level else 0.04
            self._duck_level += (duck_target - self._duck_level) * step
            combined = mix_sfx * self._duck_level + mix_v
            outdata[:] = np.tanh(combined * 0.95).astype(np.float32)

        self._stop_ev.clear()
        dev = _resolve_pai_output_device()
        for try_dev in ([dev, None] if dev is not None else [None]):
            try:
                st = sd.OutputStream(
                    samplerate=self.SR,
                    channels=2,
                    dtype="float32",
                    blocksize=1024,
                    device=try_dev,
                    callback=_mixer_cb,
                )
                st.start()
                with self._lock:
                    self._stream = st
                return True
            except Exception:
                continue
        return False

    def _push_stereo(self, mono_or_lr, *, pan: float = 0.0, gain: float = 1.0, is_voice: bool = False) -> None:
        if self._is_muted() or self._np is None or not self._ensure_stream():
            return
        np = self._np
        arr = mono_or_lr
        if arr.ndim == 1:
            p = max(-0.85, min(0.85, float(pan)))
            g_l = math.sqrt(0.5 * (1.0 - p))
            g_r = math.sqrt(0.5 * (1.0 + p))
            arr = np.stack([arr * g_l, arr * g_r], axis=1).astype(np.float32)
        with self._lock:
            if not is_voice and len(self._voices) >= self.MAX_VOICES:
                return
            self._voices.append([arr, 0, float(gain), bool(is_voice)])

    def _winsound_fallback_tone(self, freq: float, dur_s: float, vol: float = 0.25) -> None:
        if platform.system() != "Windows" or self._is_muted():
            return
        try:
            import winsound
            sr = 22050
            n = max(1, int(sr * dur_s))
            pcm = array.array("h")
            for i in range(n):
                t = i / float(sr)
                env = min(1.0, t / 0.005) * math.exp(-t * 18.0)
                val = int(max(-32767, min(32767, math.sin(math.tau * freq * t) * env * vol * 32767)))
                pcm.append(val)
            wav_bytes = _pcm_to_wav_bytes(pcm.tobytes(), sr=sr)
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass

    def play_countdown_tick(self, sec_left: int) -> None:
        """Play crisp holographic countdown pip for ``sec_left`` in ``1..10``."""
        if self._is_muted():
            return
        sec = max(1, min(10, int(sec_left)))
        if self._np is not None and self._sd is not None:
            self._ensure_bank()
            buf = self._pips.get(sec)
            if buf is not None:
                self._push_stereo(buf, pan=0.0, gain=0.82)
                return
        self._winsound_fallback_tone(988.0 if sec <= 3 else 784.0, 0.16)

    def play_launch(self, pan: float = 0.0) -> None:
        """Play a firework launch whoosh/whistle panned at ``pan`` in ``[-1, 1]``."""
        if self._is_muted() or self._np is None or self._sd is None:
            return
        now_m = time.monotonic()
        if (now_m - self._last_launch_mono) < 0.065:
            return
        self._last_launch_mono = now_m
        self._ensure_bank()
        if self._launches:
            self._push_stereo(self._rng.choice(self._launches), pan=pan, gain=0.38)

    def play_burst(self, pan: float = 0.0, *, finale: bool = False) -> None:
        """Play multi-layered aerial firework boom + firecracker crackle bursts."""
        if self._is_muted():
            return
        now_m = time.monotonic()
        if self._np is not None and self._sd is not None:
            self._ensure_bank()
            if (now_m - self._last_boom_mono) >= (0.055 if finale else 0.085) and self._booms:
                self._last_boom_mono = now_m
                self._push_stereo(self._rng.choice(self._booms), pan=pan, gain=0.72 if finale else 0.64)
            if (now_m - self._last_crackle_mono) >= (0.050 if finale else 0.095):
                self._last_crackle_mono = now_m
                if self._crackles and (finale or self._rng.random() < 0.72):
                    self._push_stereo(self._rng.choice(self._crackles), pan=pan * 0.7, gain=0.52)
                if self._strings and ((finale and self._rng.random() < 0.65) or self._rng.random() < 0.25):
                    self._push_stereo(self._rng.choice(self._strings), pan=pan * 0.85, gain=0.46)
            return
        if (now_m - self._last_boom_mono) >= 0.22:
            self._last_boom_mono = now_m
            self._winsound_fallback_tone(82.0, 0.22, vol=0.35)

    def prewarm_voice(self, phrases: list[str]) -> None:
        """Pre-synthesize SAPI greeting PCM cleanly in a background thread."""
        clean = [str(p).strip() for p in phrases if str(p).strip()]
        if not clean or self._is_muted():
            return
        with self._lock:
            missing = [p for p in clean if p not in self._voice_cache]
            if not missing or not self._warm_done.is_set():
                return
            self._warm_done.clear()
        prefs = _read_pai_voice_prefs()

        def _worker() -> None:
            try:
                raw_map = _synth_sapi_batch(missing, voice_name=prefs.get("voice_name", "Charon"))
                for phrase, pcm_bytes in raw_map.items():
                    self._cache_pcm_phrase(phrase, pcm_bytes)
            finally:
                self._warm_done.set()

        threading.Thread(target=_worker, daemon=True, name="PAINewYearVoiceWarm").start()

    def _cache_pcm_phrase(self, phrase: str, pcm_bytes: bytes) -> None:
        if not pcm_bytes:
            return
        if self._np is not None:
            np = self._np
            mono_24 = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
            if mono_24.size == 0:
                return
            target_len = max(1, int(round(mono_24.size * (self.SR / 24000.0))))
            xs = np.linspace(0.0, float(mono_24.size - 1), target_len, dtype=np.float32)
            up = np.interp(xs, np.arange(mono_24.size, dtype=np.float32), mono_24).astype(np.float32)
            lr = np.stack([up, up], axis=1).astype(np.float32)
            with self._lock:
                self._voice_cache[phrase] = lr
        else:
            with self._lock:
                self._voice_cache[phrase] = _pcm_to_wav_bytes(pcm_bytes, sr=24000)

    def pulse_voice_duck(self, seconds: float = 4.2) -> None:
        self._duck_until_mono = max(self._duck_until_mono, time.monotonic() + float(seconds))

    def _play_cached_item(self, item) -> None:
        if item is None or self._is_muted():
            return
        if self._np is not None and self._sd is not None:
            self._push_stereo(item, pan=0.0, gain=0.95, is_voice=True)
        elif isinstance(item, bytes) and platform.system() == "Windows":
            try:
                import winsound
                winsound.PlaySound(item, winsound.SND_MEMORY | winsound.SND_ASYNC)
            except Exception:
                pass

    def play_cached_or_synth_voice(self, text: str) -> None:
        """Speak *text* using pre-cached PAI SAPI voice or synth inline in a worker."""
        msg = (text or "").strip()
        if not msg or self._is_muted():
            return
        with self._lock:
            cached = self._voice_cache.get(msg)
        if cached is not None:
            self._play_cached_item(cached)
            return

        prefs = _read_pai_voice_prefs()

        def _worker() -> None:
            self._warm_done.wait(timeout=3.0)
            if self._stop_ev.is_set() or self._is_muted():
                return
            with self._lock:
                item = self._voice_cache.get(msg)
            if item is None:
                raw_map = _synth_sapi_batch([msg], voice_name=prefs.get("voice_name", "Charon"))
                pcm_bytes = raw_map.get(msg)
                if not pcm_bytes or self._stop_ev.is_set() or self._is_muted():
                    return
                self._cache_pcm_phrase(msg, pcm_bytes)
                with self._lock:
                    item = self._voice_cache.get(msg)
            self._play_cached_item(item)

        threading.Thread(target=_worker, daemon=True, name="PAINewYearVoiceSpeak").start()

    def stop_all(self) -> None:
        """Immediately silence all active sound effects and voice tracks."""
        self._stop_ev.set()
        self._duck_until_mono = 0.0
        with self._lock:
            self._voices.clear()
            st = self._stream
            self._stream = None
        if st is not None:
            try:
                st.stop()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass
        if platform.system() == "Windows":
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:
                pass


# ── Countdown Widget ──────────────────────────────────────────────────────────
class CountdownWidget(QWidget):
    """Frameless top-centre holographic New Year countdown panel (~30 FPS)."""

    WIDTH = 340
    HEIGHT = 150

    def __init__(self, target_year: int, total_seconds: int = COUNTDOWN_START_SECONDS, sync_label: str = ""):
        super().__init__(None)
        self._target_year = int(target_year)
        self._total_seconds = max(1, int(total_seconds))
        self._remaining = float(self._total_seconds)
        self._now = datetime.now()
        self._sync_label = sync_label
        self._phase = 0.0
        self._last_tick = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("P.A.I. New Year Countdown")
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self._position_top_centre()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)  # ~30 FPS
        self._anim_timer.timeout.connect(self._on_anim)
        self._anim_timer.start()

    def _position_top_centre(self) -> None:
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        geo = scr.availableGeometry()
        x = geo.x() + (geo.width() - self.WIDTH) // 2
        y = geo.y() + 18
        self.move(x, y)

    def update_clock(self, remaining_seconds: float, now_dt: datetime, sync_label: str = "") -> None:
        self._remaining = max(0.0, float(remaining_seconds))
        self._now = now_dt
        if sync_label:
            self._sync_label = sync_label

    def _on_anim(self) -> None:
        self._phase = (self._phase + 0.06) % (math.tau * 100.0)
        self.update()

    def closeEvent(self, event) -> None:
        self._anim_timer.stop()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w, h = self.WIDTH, self.HEIGHT
        outer = QRectF(3, 3, w - 6, h - 6)

        # Dark translucent holographic glass panel
        bg_path = QPainterPath()
        bg_path.addRoundedRect(outer, 14, 14)
        p.fillPath(bg_path, QColor(5, 13, 25, 222))

        # Subtle glowing cyan frame + inner highlight line
        for pen_w, alpha in ((5.0, 28), (2.4, 70), (1.3, 225)):
            p.setPen(QPen(QColor(0, 229, 255, alpha), pen_w))
            p.drawRoundedRect(outer, 14, 14)

        inner = outer.adjusted(5, 5, -5, -5)
        p.setPen(QPen(QColor(0, 229, 255, 45), 1.0))
        p.drawRoundedRect(inner, 10, 10)

        # Corner HUD brackets
        b = 11.0
        p.setPen(QPen(QColor(0, 229, 255, 210), 2.0))
        for cx, sx, cy, sy in (
            (outer.left() + 6, 1, outer.top() + 6, 1),
            (outer.right() - 6, -1, outer.top() + 6, 1),
            (outer.left() + 6, 1, outer.bottom() - 6, -1),
            (outer.right() - 6, -1, outer.bottom() - 6, -1),
        ):
            p.drawLine(QPointF(cx, cy), QPointF(cx + sx * b, cy))
            p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * b))

        # Rotating holographic rings (left focal zone)
        rcx, rcy = 76.0, h * 0.5
        rad_out = 51.0
        rad_mid = 41.0
        rad_in = 32.0

        # Background track
        p.setPen(QPen(QColor(0, 229, 255, 45), 2.0))
        p.drawEllipse(QPointF(rcx, rcy), rad_out, rad_out)
        p.setPen(QPen(QColor(0, 229, 255, 32), 1.2))
        p.drawEllipse(QPointF(rcx, rcy), rad_in, rad_in)

        # Progress arc matching remaining seconds
        frac = max(0.0, min(1.0, self._remaining / float(self._total_seconds)))
        p.setPen(QPen(QColor(0, 229, 255, 225), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(
            QRectF(rcx - rad_out, rcy - rad_out, rad_out * 2, rad_out * 2),
            90 * 16,
            int(-360.0 * frac * 16),
        )

        # Counter-rotating segmented holographic arcs
        deg_cw = math.degrees(self._phase * 1.1) % 360.0
        deg_ccw = -math.degrees(self._phase * 1.7) % 360.0
        p.setPen(QPen(QColor(140, 247, 255, 195), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        mid_rect = QRectF(rcx - rad_mid, rcy - rad_mid, rad_mid * 2, rad_mid * 2)
        for offset in (0.0, 120.0, 240.0):
            p.drawArc(mid_rect, int((deg_cw + offset) * 16), int(62 * 16))

        p.setPen(QPen(QColor(255, 209, 102, 170), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        in_rect = QRectF(rcx - rad_in, rcy - rad_in, rad_in * 2, rad_in * 2)
        for offset in (30.0, 210.0):
            p.drawArc(in_rect, int((deg_ccw + offset) * 16), int(95 * 16))

        # Big seconds-remaining readout inside ring
        secs_disp = max(0, int(math.ceil(self._remaining)))
        f_sec = QFont("Consolas", 25, QFont.Weight.Bold)
        p.setFont(f_sec)
        sec_rect = QRectF(rcx - 38, rcy - 22, 76, 44)
        p.setPen(QColor(0, 229, 255, 95))
        p.drawText(sec_rect.translated(0, 1), Qt.AlignmentFlag.AlignCenter, f"{secs_disp:02d}")
        p.setPen(QColor(232, 252, 255))
        p.drawText(sec_rect, Qt.AlignmentFlag.AlignCenter, f"{secs_disp:02d}")

        # Right telemetry column: label, live HH:MM:SS clock, date, and P.A.I. branding
        rx = 144.0
        rw = w - rx - 18.0

        f_lbl = QFont("Consolas", 9, QFont.Weight.Bold)
        f_lbl.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.2)
        p.setFont(f_lbl)
        p.setPen(QColor(0, 229, 255, 225))
        p.drawText(QRectF(rx, 20, rw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "NEW YEAR IN")

        f_clk = QFont("Consolas", 22, QFont.Weight.Bold)
        p.setFont(f_clk)
        p.setPen(QColor(242, 252, 255))
        p.drawText(
            QRectF(rx, 42, rw, 36),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._now.strftime("%H:%M:%S"),
        )

        f_date = QFont("Consolas", 9)
        p.setFont(f_date)
        p.setPen(QColor(152, 208, 228, 210))
        date_str = f"{self._now.strftime('%d %b %Y').upper()} -> {self._target_year}"
        p.drawText(QRectF(rx, 82, rw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, date_str)

        # Divider + P.A.I. branding footer
        p.setPen(QPen(QColor(0, 229, 255, 65), 1.0))
        p.drawLine(QPointF(rx, 108), QPointF(w - 18, 108))

        f_brand = QFont("Consolas", 9, QFont.Weight.Bold)
        f_brand.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.6)
        p.setFont(f_brand)
        p.setPen(QColor(0, 229, 255, 235))
        p.drawText(QRectF(rx, 114, rw, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "P.A.I.")
        if self._sync_label:
            f_sync = QFont("Consolas", 8)
            p.setFont(f_sync)
            p.setPen(QColor(135, 225, 190, 195))
            p.drawText(QRectF(rx, 114, rw, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._sync_label)
        p.end()


# ── Firework Physics & Multi-Screen Celebration Overlay ───────────────────────
@dataclass
class _Rocket:
    x: float
    y: float
    vx: float
    vy: float
    target_y: float
    palette: tuple[QColor, QColor, QColor]
    trail: list[tuple[float, float]]
    spark_count: int


@dataclass
class _Spark:
    x: float
    y: float
    px: float
    py: float
    vx: float
    vy: float
    age: float
    life: float
    drag: float
    gravity: float
    size: float
    color_glow: QColor
    color_core: QColor
    twinkle: float


@dataclass
class _Shockwave:
    x: float
    y: float
    radius: float
    max_radius: float
    age: float
    life: float
    color: QColor


@dataclass
class _Star:
    nx: float
    ny: float
    size: float
    phase: float
    speed: float


class _FireworkSim:
    """Self-contained 60 FPS rocket + spark + shockwave + starfield simulation."""

    def __init__(
        self,
        width: int,
        height: int,
        duration_s: float,
        on_launch: Callable[[float], None] | None = None,
        on_burst: Callable[[float, bool], None] | None = None,
    ):
        self._rng = random.Random()
        self.w = max(320, int(width))
        self.h = max(240, int(height))
        self.duration_s = max(5.0, float(duration_s))
        self.elapsed = 0.0
        self._on_launch = on_launch
        self._on_burst = on_burst
        self._next_launch = 0.05
        self.rockets: list[_Rocket] = []
        self.sparks: list[_Spark] = []
        self.shockwaves: list[_Shockwave] = []
        self.stars: list[_Star] = [
            _Star(
                nx=self._rng.random(),
                ny=self._rng.random() * 0.88,
                size=0.9 + self._rng.random() * 1.8,
                phase=self._rng.random() * math.tau,
                speed=1.2 + self._rng.random() * 2.8,
            )
            for _ in range(95)
        ]

    def resize(self, width: int, height: int) -> None:
        self.w = max(320, int(width))
        self.h = max(240, int(height))

    def _pan_for_x(self, x: float) -> float:
        return max(-0.85, min(0.85, ((float(x) / float(max(1, self.w))) - 0.5) * 1.5))

    def _spawn_rocket(self) -> None:
        x = self.w * (0.10 + 0.80 * self._rng.random())
        y = float(self.h + 10)
        target_y = self.h * (0.16 + 0.42 * self._rng.random())
        travel = max(140.0, y - target_y)
        # Launch speed sized so gravity peaks right around target_y
        g_rocket = 260.0
        vy = -math.sqrt(2.0 * g_rocket * travel) * (0.98 + 0.06 * self._rng.random())
        vx = (self._rng.random() - 0.5) * 140.0
        palette = self._rng.choice(_FIREWORK_PALETTES)
        spark_count = self._rng.randint(90, 150)
        self.rockets.append(
            _Rocket(
                x=x, y=y, vx=vx, vy=vy,
                target_y=target_y,
                palette=palette,
                trail=[(x, y)],
                spark_count=spark_count,
            )
        )
        if self._on_launch is not None:
            self._on_launch(self._pan_for_x(x))

    def _explode(self, r: _Rocket) -> None:
        c_main, c_mid, c_core = r.palette
        if self._on_burst is not None:
            finale = self.elapsed >= (self.duration_s - 3.2)
            self._on_burst(self._pan_for_x(r.x), finale)
        self.shockwaves.append(
            _Shockwave(
                x=r.x,
                y=r.y,
                radius=6.0,
                max_radius=62.0 + self._rng.random() * 54.0,
                age=0.0,
                life=0.45 + self._rng.random() * 0.18,
                color=c_main,
            )
        )
        base_speed = min(self.w, self.h) * (0.24 + 0.16 * self._rng.random())
        ring_mode = self._rng.random() < 0.35
        for i in range(r.spark_count):
            ang = (i / float(r.spark_count)) * math.tau + (self._rng.random() - 0.5) * 0.16
            if ring_mode and i % 3 == 0:
                spd = base_speed * (0.52 + 0.12 * self._rng.random())
                glow_col = c_mid
            else:
                spd = base_speed * (0.45 + 0.72 * math.sqrt(self._rng.random()))
                glow_col = c_main if (i % 4) else c_mid
            self.sparks.append(
                _Spark(
                    x=r.x,
                    y=r.y,
                    px=r.x,
                    py=r.y,
                    vx=math.cos(ang) * spd + r.vx * 0.2,
                    vy=math.sin(ang) * spd - 18.0,
                    age=0.0,
                    life=1.25 + self._rng.random() * 1.15,
                    drag=1.6 + self._rng.random() * 1.1,
                    gravity=175.0 + self._rng.random() * 65.0,
                    size=1.8 + self._rng.random() * 2.2,
                    color_glow=glow_col,
                    color_core=c_core,
                    twinkle=self._rng.random() * math.tau,
                )
            )

    def step(self, dt: float) -> None:
        dt = max(0.001, min(0.05, float(dt)))
        self.elapsed += dt

        # Launch cadence: heavy start, steady middle, grand finale in last 3 seconds
        if self.elapsed < self.duration_s - 0.8 and self.elapsed >= self._next_launch:
            finale = self.elapsed >= (self.duration_s - 3.2)
            opening = self.elapsed < 4.5
            if finale:
                burst_n = self._rng.randint(2, 3)
                gap = 0.14 + self._rng.random() * 0.12
            elif opening:
                burst_n = self._rng.randint(1, 2)
                gap = 0.20 + self._rng.random() * 0.16
            else:
                burst_n = 1
                gap = 0.40 + self._rng.random() * 0.30
            for _ in range(burst_n):
                self._spawn_rocket()
            self._next_launch = self.elapsed + gap

        # Step rockets
        alive_rockets: list[_Rocket] = []
        for r in self.rockets:
            r.x += r.vx * dt
            r.y += r.vy * dt
            r.vy += 260.0 * dt
            r.trail.append((r.x, r.y))
            if len(r.trail) > 14:
                r.trail.pop(0)
            if r.y <= r.target_y or r.vy >= -25.0:
                self._explode(r)
            else:
                alive_rockets.append(r)
        self.rockets = alive_rockets

        # Step sparks
        alive_sparks: list[_Spark] = []
        for s in self.sparks:
            s.age += dt
            if s.age >= s.life:
                continue
            s.px, s.py = s.x, s.y
            damp = math.exp(-s.drag * dt)
            s.vx *= damp
            s.vy = s.vy * damp + s.gravity * dt
            s.x += s.vx * dt
            s.y += s.vy * dt
            alive_sparks.append(s)
        self.sparks = alive_sparks

        # Step shockwaves
        alive_waves: list[_Shockwave] = []
        for wv in self.shockwaves:
            wv.age += dt
            if wv.age >= wv.life:
                continue
            t = wv.age / wv.life
            wv.radius = wv.max_radius * (1.0 - (1.0 - t) ** 2.2)
            alive_waves.append(wv)
        self.shockwaves = alive_waves


class CelebrationOverlay(QWidget):
    """Fullscreen 60 FPS fireworks & P.A.I. New Year celebration on one screen."""

    def __init__(
        self,
        screen,
        target_year: int,
        duration_s: float = CELEBRATION_SECONDS,
        on_dismiss: Callable[[], None] | None = None,
        on_launch: Callable[[float], None] | None = None,
        on_burst: Callable[[float, bool], None] | None = None,
        start_mono: float | None = None,
    ):
        super().__init__(None)
        self._screen = screen
        self._target_year = int(target_year)
        self._duration_s = max(5.0, float(duration_s))
        self._on_dismiss = on_dismiss or (lambda: None)

        geo = screen.geometry()
        self._sim = _FireworkSim(
            geo.width(),
            geo.height(),
            duration_s=self._duration_s,
            on_launch=on_launch,
            on_burst=on_burst,
        )
        self._start_mono = start_mono
        self._last_t = None
        self._ring_phase = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setWindowTitle("P.A.I. New Year Celebration")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(geo)

        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.activated.connect(self._on_dismiss)

        self._frame_timer = QTimer(self)
        self._frame_timer.setInterval(16)  # ~60 FPS
        self._frame_timer.timeout.connect(self._on_frame)

    def show_on_screen(self) -> None:
        self.winId()
        wh = self.windowHandle()
        if wh is not None and self._screen is not None:
            try:
                wh.setScreen(self._screen)
            except Exception:
                pass
        geo = self._screen.geometry()
        self.setGeometry(geo)
        self._sim.resize(geo.width(), geo.height())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self._frame_timer.start()

    def _on_frame(self) -> None:
        now = time.monotonic()
        if self._start_mono is None:
            self._start_mono = now
        dt = 0.016 if self._last_t is None else max(0.004, min(0.05, now - self._last_t))
        self._last_t = now
        self._ring_phase += dt
        self._sim.step(dt)
        real_elapsed = max(self._sim.elapsed, now - self._start_mono)
        self._sim.elapsed = real_elapsed
        self.update()
        if real_elapsed >= self._duration_s:
            self._on_dismiss()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._on_dismiss()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        self._on_dismiss()
        event.accept()

    def closeEvent(self, event) -> None:
        self._frame_timer.stop()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:
        w, h = max(1, self.width()), max(1, self.height())
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 1. Deep radial-gradient night sky
        bg_grad = QRadialGradient(QPointF(w * 0.5, h * 0.45), max(w, h) * 0.72)
        bg_grad.setColorAt(0.0, QColor(10, 22, 48))
        bg_grad.setColorAt(0.55, QColor(5, 10, 24))
        bg_grad.setColorAt(1.0, QColor(2, 4, 10))
        p.fillRect(0, 0, w, h, QBrush(bg_grad))

        # 2. Twinkling starfield
        t_now = self._sim.elapsed
        p.setPen(Qt.PenStyle.NoPen)
        for st in self._sim.stars:
            tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(st.phase + t_now * st.speed))
            p.setBrush(QColor(215, 242, 255, int(190 * tw)))
            r = st.size * (0.75 + 0.35 * tw)
            p.drawEllipse(QPointF(st.nx * w, st.ny * h), r, r)

        # 3. Additive fireworks layer (rockets, shockwaves, glow pass + bright core pass)
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        # Rocket trails & heads
        for r in self._sim.rockets:
            n_tr = len(r.trail)
            if n_tr >= 2:
                for i in range(1, n_tr):
                    f = i / float(n_tr)
                    col = QColor(r.palette[1])
                    col.setAlpha(int(180 * (f * f)))
                    p.setPen(QPen(col, 1.4 + 2.2 * f, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(QPointF(*r.trail[i - 1]), QPointF(*r.trail[i]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawEllipse(QPointF(r.x, r.y), 2.8, 2.8)

        # Expanding shockwave rings
        for wv in self._sim.shockwaves:
            k = 1.0 - (wv.age / wv.life)
            c = QColor(wv.color)
            c.setAlpha(int(155 * (k * k)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(c, 1.4 + 2.6 * k))
            p.drawEllipse(QPointF(wv.x, wv.y), wv.radius, wv.radius)

        # Glow pass + Core pass for sparks
        for s in self._sim.sparks:
            life_left = max(0.0, 1.0 - (s.age / s.life))
            flicker = 0.72 + 0.28 * math.sin(s.age * 24.0 + s.twinkle)
            fade = (life_left ** 1.35) * flicker

            cg = QColor(s.color_glow)
            cg.setAlpha(int(155 * fade))
            p.setPen(QPen(cg, s.size * 3.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s.px, s.py), QPointF(s.x, s.y))

            cc = QColor(s.color_core)
            cc.setAlpha(int(245 * min(1.0, fade * 1.25)))
            p.setPen(QPen(cc, max(1.0, s.size * 0.95), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s.px, s.py), QPointF(s.x, s.y))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(cc)
            p.drawEllipse(QPointF(s.x, s.y), max(0.9, s.size * 0.65), max(0.9, s.size * 0.65))

        p.restore()

        # 4. Centre Holographic Rings & Celebration Typography (fade-in 1.2s, fade-out last 1.5s)
        in_alpha = min(1.0, self._sim.elapsed / 1.2)
        out_alpha = min(1.0, max(0.0, (self._duration_s - self._sim.elapsed) / 1.5))
        master_alpha = max(0.0, min(in_alpha, out_alpha))
        if master_alpha <= 0.01:
            p.end()
            return

        cx, cy = w * 0.5, h * 0.45
        scale = 0.86 + 0.14 * (1.0 - (1.0 - in_alpha) ** 2.2)

        p.save()
        p.translate(cx, cy)
        p.scale(scale, scale)

        # Ambient holographic aura behind centre text
        halo = QRadialGradient(QPointF(0, 0), min(w, h) * 0.34)
        halo.setColorAt(0.0, QColor(0, 229, 255, int(65 * master_alpha)))
        halo.setColorAt(0.5, QColor(0, 140, 255, int(22 * master_alpha)))
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.fillRect(QRectF(-min(w, h) * 0.36, -min(w, h) * 0.36, min(w, h) * 0.72, min(w, h) * 0.72), halo)

        # Rotating concentric holographic arcs
        base_r = max(125.0, min(w, h) * 0.22)
        a_cw = (self._ring_phase * 26.0) % 360.0
        a_ccw = (-self._ring_phase * 38.0) % 360.0

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 229, 255, int(95 * master_alpha)), 1.5))
        p.drawEllipse(QPointF(0, 0), base_r, base_r)

        p.setPen(QPen(QColor(0, 229, 255, int(190 * master_alpha)), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        r1 = QRectF(-base_r * 1.12, -base_r * 1.12, base_r * 2.24, base_r * 2.24)
        for seg in (0.0, 90.0, 180.0, 270.0):
            p.drawArc(r1, int((a_cw + seg) * 16), int(46 * 16))

        p.setPen(QPen(QColor(255, 209, 102, int(150 * master_alpha)), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        r2 = QRectF(-base_r * 0.86, -base_r * 0.86, base_r * 1.72, base_r * 1.72)
        for seg in (25.0, 145.0, 265.0):
            p.drawArc(r2, int((a_ccw + seg) * 16), int(68 * 16))

        # Radial tick marks
        p.setPen(QPen(QColor(200, 248, 255, int(125 * master_alpha)), 1.2))
        for i in range(36):
            ang = math.radians(i * 10.0 + a_cw * 0.4)
            r_a = base_r * 1.02
            r_b = base_r * (1.07 if i % 3 == 0 else 1.045)
            p.drawLine(
                QPointF(math.cos(ang) * r_a, math.sin(ang) * r_a),
                QPointF(math.cos(ang) * r_b, math.sin(ang) * r_b),
            )

        # Headline: HAPPY NEW YEAR
        title_pt = max(24, int(min(w, h) * 0.044))
        f_title = QFont("Segoe UI", title_pt, QFont.Weight.Bold)
        f_title.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 7.0)
        p.setFont(f_title)
        title_rect = QRectF(-w * 0.46, -title_pt * 2.15, w * 0.92, title_pt * 1.6)
        for dy, alpha_mul in ((0, 0.25), (2, 0.45)):
            p.setPen(QColor(0, 229, 255, int(255 * alpha_mul * master_alpha)))
            p.drawText(title_rect.translated(0, dy), Qt.AlignmentFlag.AlignCenter, "HAPPY NEW YEAR")
        p.setPen(QColor(244, 252, 255, int(255 * master_alpha)))
        p.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, "HAPPY NEW YEAR")

        # Year (always dynamic, never hardcoded)
        yr_pt = max(40, int(min(w, h) * 0.088))
        f_year = QFont("Consolas", yr_pt, QFont.Weight.Bold)
        f_year.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 10.0)
        p.setFont(f_year)
        yr_rect = QRectF(-w * 0.46, -yr_pt * 0.55, w * 0.92, yr_pt * 1.35)
        yr_txt = str(self._target_year)
        for dx, dy, col in (
            (0, 0, QColor(0, 229, 255, int(90 * master_alpha))),
            (0, 3, QColor(255, 209, 102, int(115 * master_alpha))),
        ):
            p.setPen(col)
            p.drawText(yr_rect.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, yr_txt)
        p.setPen(QColor(255, 240, 195, int(255 * master_alpha)))
        p.drawText(yr_rect, Qt.AlignmentFlag.AlignCenter, yr_txt)

        # Rotating wishes below headline (changes every 5 seconds)
        if WISHES:
            slot = int(self._sim.elapsed // 5.0)
            wish_t = self._sim.elapsed - slot * 5.0
            w_in = min(1.0, wish_t / 0.55)
            w_out = min(1.0, max(0.0, (5.0 - wish_t) / 0.45))
            w_alpha = master_alpha * min(w_in, w_out)
            wish_text = _format_wish(WISHES[slot % len(WISHES)])
            wish_pt = max(13, int(min(w, h) * 0.019))
            f_wish = QFont("Segoe UI", wish_pt, QFont.Weight.Medium)
            p.setFont(f_wish)
            wish_rect = QRectF(-w * 0.42, yr_pt * 0.95, w * 0.84, wish_pt * 2.6)
            p.setPen(QColor(0, 229, 255, int(75 * w_alpha)))
            p.drawText(wish_rect.translated(0, 1), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, wish_text)
            p.setPen(QColor(214, 246, 255, int(245 * w_alpha)))
            p.drawText(wish_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, wish_text)

        p.restore()

        # 5. Subtle HUD footer
        f_foot = QFont("Consolas", 10, QFont.Weight.Bold)
        f_foot.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.4)
        p.setFont(f_foot)
        p.setPen(QColor(0, 229, 255, int(175 * master_alpha)))
        p.drawText(
            QRectF(0, h - 42, w, 24),
            Qt.AlignmentFlag.AlignCenter,
            "— P.A.I. PROTOCOL · ESC TO CLOSE —",
        )
        p.end()


# ── Local Time Watcher & Lifecycle Controller ─────────────────────────────────
class NewYearWatcher(QObject):
    """QObject checking real-time calibrated clock every 80 ms for New Year events."""

    def __init__(
        self,
        app: QApplication,
        *,
        marker_path: Path | None = None,
        now_fn: Callable[[], datetime] | None = None,
        persist_marker: bool = True,
        on_all_finished: Callable[[], None] | None = None,
        countdown_seconds: int = COUNTDOWN_START_SECONDS,
        celebration_seconds: int = CELEBRATION_SECONDS,
        speak_fn: Callable[[str], bool | None] | None = None,
        is_muted_fn: Callable[[], bool] | None = None,
        enable_audio: bool = True,
        enable_ntp: bool | None = None,
    ):
        super().__init__(app)
        self._app = app
        self._marker_path = marker_path or _MARKER_PATH
        use_ntp = (now_fn is None) if enable_ntp is None else bool(enable_ntp)
        self._clock = _RealtimeClock(auto_sync=use_ntp)
        self._now_fn = now_fn or self._clock.now
        self._persist_marker = bool(persist_marker)
        self._on_all_finished = on_all_finished
        self._countdown_seconds = max(1, int(countdown_seconds))
        self._celebration_seconds = max(5, int(celebration_seconds))
        self._speak_fn = speak_fn
        self._ext_muted_fn = is_muted_fn

        self._audio = _NewYearAudio(muted_fn=self._is_muted, enabled=enable_audio)
        self._countdown_win: CountdownWidget | None = None
        self._overlays: list[CelebrationOverlay] = []
        self._celebration_active = False
        self._celebrated_year_in_proc: int | None = None
        self._last_countdown_beep_sec: int | None = None
        self._prewarmed_year: int | None = None
        self._celebration_start_mono: float = 0.0
        self._celebration_target_year: int = 0
        self._spoken_milestones: set[int] = set()

        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def attach_voice_hooks(
        self,
        *,
        speak_fn: Callable[[str], bool | None] | None = None,
        is_muted_fn: Callable[[], bool] | None = None,
    ) -> None:
        """Attach PAI live speech / mute callbacks once PaiLive initializes."""
        if speak_fn is not None:
            self._speak_fn = speak_fn
        if is_muted_fn is not None:
            self._ext_muted_fn = is_muted_fn

    def _is_muted(self) -> bool:
        if self._ext_muted_fn is not None:
            try:
                if self._ext_muted_fn():
                    return True
            except Exception:
                pass
        try:
            for w in QApplication.topLevelWidgets():
                if hasattr(w, "_muted") and bool(getattr(w, "_muted", False)):
                    return True
        except Exception:
            pass
        return False

    def _greeting_phrases(self, target_year: int) -> list[str]:
        opening = (
            f"Happy New Year {target_year}! {_format_wish(WISHES[0])}"
            if WISHES
            else f"Happy New Year {target_year}, {OWNER_NAME}!"
        )
        phrases = [opening]
        if len(WISHES) > 2:
            phrases.append(_format_wish(WISHES[2]))
        if len(WISHES) > 4:
            phrases.append(_format_wish(WISHES[4]))
        return phrases

    def _speak_greeting(self, text: str) -> None:
        if self._is_muted():
            return
        handled = False
        if self._speak_fn is not None:
            try:
                res = self._speak_fn(text)
                handled = True if res is None else bool(res)
            except Exception:
                handled = False
        if handled:
            self._audio.pulse_voice_duck(4.4)
        else:
            self._audio.play_cached_or_synth_voice(text)

    @property
    def celebration_active(self) -> bool:
        return self._celebration_active

    @property
    def countdown_active(self) -> bool:
        return self._countdown_win is not None

    def stop(self) -> None:
        self._timer.stop()
        self._close_countdown()
        self.dismiss_celebration()
        self._audio.stop_all()

    def _close_countdown(self) -> None:
        self._last_countdown_beep_sec = None
        win = self._countdown_win
        self._countdown_win = None
        if win is not None:
            try:
                win.close()
                win.deleteLater()
            except Exception:
                pass

    def _show_or_update_countdown(self, target_year: int, remaining: float, now: datetime) -> None:
        sync_lbl = self._clock.status_label
        if self._countdown_win is None:
            self._countdown_win = CountdownWidget(
                target_year=target_year,
                total_seconds=self._countdown_seconds,
                sync_label=sync_lbl,
            )
            self._countdown_win.show()
        self._countdown_win.update_clock(remaining, now, sync_label=sync_lbl)

        secs_left = max(0, int(math.ceil(remaining)))
        if 1 <= secs_left <= 10:
            if self._last_countdown_beep_sec is None or secs_left < self._last_countdown_beep_sec:
                self._last_countdown_beep_sec = secs_left
                self._audio.play_countdown_tick(secs_left)
            if self._prewarmed_year != target_year:
                self._prewarmed_year = target_year
                self._audio.prewarm_voice(self._greeting_phrases(target_year))

    def launch_celebration(self, target_year: int, *, record_marker: bool = True) -> None:
        if self._celebration_active:
            return
        self._close_countdown()
        self._celebration_active = True
        self._celebration_start_mono = time.monotonic()
        self._celebration_target_year = int(target_year)
        self._spoken_milestones.clear()
        self._celebrated_year_in_proc = int(target_year)
        if record_marker and self._persist_marker:
            _write_done_year(int(target_year), self._marker_path)
        self._audio.prewarm_voice(self._greeting_phrases(int(target_year)))

        screens = list(QApplication.screens() or [])
        if not screens:
            pri = QApplication.primaryScreen()
            if pri is not None:
                screens = [pri]

        overlays: list[CelebrationOverlay] = []
        for idx, scr in enumerate(screens):
            is_primary_audio = (idx == 0)
            ov = CelebrationOverlay(
                scr,
                target_year=target_year,
                duration_s=float(self._celebration_seconds),
                on_dismiss=self.dismiss_celebration,
                on_launch=self._audio.play_launch if is_primary_audio else None,
                on_burst=(lambda pan, fin: self._audio.play_burst(pan, finale=fin)) if is_primary_audio else None,
                start_mono=self._celebration_start_mono,
            )
            overlays.append(ov)
        self._overlays = overlays
        for ov in overlays:
            ov.show_on_screen()

    def dismiss_celebration(self) -> None:
        overlays = self._overlays
        self._overlays = []
        was_active = self._celebration_active
        self._celebration_active = False
        self._spoken_milestones.clear()
        self._audio.stop_all()
        for ov in overlays:
            try:
                ov.close()
                ov.deleteLater()
            except Exception:
                pass
        if was_active and self._on_all_finished is not None:
            self._on_all_finished()

    def _drive_celebration_voice(self) -> None:
        if not self._celebration_active:
            return
        el = time.monotonic() - self._celebration_start_mono
        phrases = self._greeting_phrases(self._celebration_target_year)
        schedule: list[tuple[int, float]] = [(0, 0.25)]
        if len(phrases) > 1 and self._celebration_seconds >= 18:
            schedule.append((1, 11.5))
        if len(phrases) > 2 and self._celebration_seconds >= 26:
            schedule.append((2, 21.0))
        for idx, at_s in schedule:
            if idx not in self._spoken_milestones and el >= at_s:
                self._spoken_milestones.add(idx)
                self._speak_greeting(phrases[idx])
                break

    def _tick(self) -> None:
        if self._celebration_active:
            self._drive_celebration_voice()
            return

        now = self._now_fn()
        self._clock.maybe_refresh(now)

        # 1. Final countdown on 31 December (default: 23:59:00 -> 00:00:00)
        if now.month == 12 and now.day == 31:
            next_year = now.year + 1
            midnight = datetime(next_year, 1, 1, 0, 0, 0)
            rem = (midnight - now).total_seconds()
            already_done = (
                self._celebrated_year_in_proc == next_year
                or (self._persist_marker and _read_done_year(self._marker_path) == next_year)
            )
            if not already_done and not self._celebration_active and 0.0 < rem <= self._countdown_seconds:
                self._show_or_update_countdown(next_year, rem, now)
            elif rem > self._countdown_seconds and self._countdown_win is not None:
                self._close_countdown()
            return

        # 2. New Year midnight arrival (or late startup within first 45s of 1 January)
        if now.month == 1 and now.day == 1:
            year = now.year
            midnight = datetime(year, 1, 1, 0, 0, 0)
            elapsed = (now - midnight).total_seconds()
            already_done = (
                self._celebrated_year_in_proc == year
                or (self._persist_marker and _read_done_year(self._marker_path) == year)
            )
            if not already_done and not self._celebration_active and 0.0 <= elapsed <= LATE_START_WINDOW_SECONDS:
                self.launch_celebration(year, record_marker=True)
            elif self._countdown_win is not None:
                self._close_countdown()


def install_new_year_celebration(app: QApplication) -> NewYearWatcher:
    """Attach the New Year watcher to *app*; caller keeps returned reference alive."""
    return NewYearWatcher(app)


# ── Standalone CLI Verification ───────────────────────────────────────────────
def _run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P.A.I. Holographic New Year Celebration")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--test", action="store_true", help="Run 10-second countdown, then full 30s celebration")
    group.add_argument("--celebrate", action="store_true", help="Launch fullscreen celebration immediately")
    args = parser.parse_args(argv)

    app = QApplication.instance() or QApplication(sys.argv)

    if args.celebrate:
        rt_clock = _RealtimeClock(auto_sync=True)
        target_year = _target_year_for_moment(rt_clock.now())
        watcher = NewYearWatcher(
            app,
            persist_marker=False,
            on_all_finished=app.quit,
            enable_ntp=True,
        )
        watcher._clock = rt_clock
        watcher.launch_celebration(target_year, record_marker=False)
        return app.exec()

    # --test: simulate the final 10 seconds leading into New Year midnight using real-time sync
    rt_clock = _RealtimeClock(auto_sync=True)
    test_target_year = _target_year_for_moment(rt_clock.now())
    t0_mono = time.monotonic()
    sim_start_midnight = datetime(test_target_year, 1, 1, 0, 0, 0) - timedelta(seconds=10.0)

    def _sim_now() -> datetime:
        return sim_start_midnight + timedelta(seconds=(time.monotonic() - t0_mono))

    watcher = NewYearWatcher(
        app,
        now_fn=_sim_now,
        persist_marker=False,
        on_all_finished=app.quit,
        countdown_seconds=10,
        celebration_seconds=CELEBRATION_SECONDS,
        enable_ntp=True,
    )
    watcher._clock = rt_clock
    watcher._tick()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(_run_cli())
