"""Role-based local wake detection for PAI (phrase + hand-clap pattern).

Supported wake triggers (matching either phrase + claps in any order within a
short pairing window):
  • Creator     : "Hey PAI wake up" + 2 hand claps
  • Normal User : "Hey Prosenjit"   + 3 hand claps

Design goals:
  • Zero latency on the real-time audio callback thread: feed() only copies and
    enqueues 16 kHz int16 blocks; DSP clap analysis, utterance segmentation, and
    phrase recognition run strictly inside WakeWordDetector's background thread.
  • 100% local & offline on Windows via a persistent in-RAM SpeechRecognitionEngine
    (System.Speech) worker combined with numpy FFT/envelope hand-clap detection.
  • Zero audio leaks while sleeping: nothing is sent to Gemini Live until a valid
    role trigger wakes PAI.
"""
from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
import io
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
from typing import Callable
import wave

import numpy as np

# Mic frames arrive at 16 kHz mono int16.
SAMPLE_RATE = 16000
DEFAULT_THRESHOLD = 0.42

# Acoustic + timing constants (sample-clock seconds so live & tests match).
_SUBFRAME_SAMPLES = 256          # 16 ms at 16 kHz
_SUBFRAME_SECS = _SUBFRAME_SAMPLES / float(SAMPLE_RATE)
_CLAP_MIN_GAP_SECS = 0.16        # ignore echo within 160 ms of a clap
_CLAP_MAX_GAP_SECS = 1.45        # max gap between consecutive claps in one burst
_CLAP_SETTLE_SECS = 0.90         # wait 0.90 s after last clap before finalizing count
_IMPULSE_VERIFY_SECS = 0.096     # verify rapid decay 48-96 ms after peak
_PAIR_WINDOW_SECS = 8.0          # phrase and claps may occur in either order within 8 s
_FIRE_COOLDOWN_SECS = 2.0        # suppress duplicate fires right after waking

_SPEECH_PREROLL_SECS = 0.42
_SPEECH_HANGOVER_SECS = 0.46
_SPEECH_MIN_VOICED_SECS = 0.24
_SPEECH_MAX_UTTERANCE_SECS = 3.80


WAKE_RULES: dict[str, dict] = {
    "creator": {
        "role": "creator",
        "label": "Creator",
        "phrase": "Hey PAI wake up",
        "required_claps": 2,
        "variants": (
            "hey pai wake up",
            "hey pi wake up",
            "hey pie wake up",
            "hey pay wake up",
            "hey p a i wake up",
            "hey pai wake me up",
            "pai wake up",
            "hey bye wake up",
            "hey bai wake up",
        ),
    },
    "normal": {
        "role": "normal",
        "label": "Normal User",
        "phrase": "Hey Prosenjit",
        "required_claps": 3,
        "variants": (
            "hey prosenjit",
            "hey prosonjit",
            "hey prasenjit",
            "hey prosanjit",
            "hey proshenjit",
            "hey proshanjit",
            "hey pro sen jit",
            "hey prosen jeet",
            "hey prasen jeet",
            "hi prosenjit",
        ),
    },
}


# Optional scipy bandpass for cleaner speech recognition on noisy laptop mics.
try:
    from scipy.signal import butter as _butter, sosfiltfilt as _sosfiltfilt
    _SPEECH_BP_SOS = _butter(4, [120, 4800], btype="bandpass", fs=SAMPLE_RATE, output="sos")
except Exception:
    _sosfiltfilt = None
    _SPEECH_BP_SOS = None


def _clean_speech_for_sapi(pcm_int16: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Denoise and normalize a speech utterance before feeding it to SAPI.

    Laptop mic arrays mix steady fan rumble, high-frequency hiss, and low vocal
    gain into short clips. Bandpass filtering + lightweight spectral subtraction
    + peak normalization lifts real utterances cleanly above the noise floor
    without sending any audio off-device.
    """
    x = np.asarray(pcm_int16, dtype=np.float32).reshape(-1) / 32768.0
    if x.size == 0:
        return np.zeros(0, dtype=np.int16)
    x -= float(np.mean(x))
    if _sosfiltfilt is not None and _SPEECH_BP_SOS is not None and sr == SAMPLE_RATE and x.size > 64:
        try:
            x = _sosfiltfilt(_SPEECH_BP_SOS, x).astype(np.float32)
        except Exception:
            pass

    # Lightweight spectral subtraction using the quietest 20% of frames as noise profile
    n_fft = 512
    hop = 128
    if x.size > n_fft * 2:
        win = np.hanning(n_fft).astype(np.float32)
        n_frames = 1 + (x.size - n_fft) // hop
        frames = np.stack([x[i * hop : i * hop + n_fft] * win for i in range(n_frames)], axis=0)
        f_rms = np.sqrt(np.mean(frames * frames, axis=1))
        n_q = max(2, int(n_frames * 0.20))
        q_idx = np.argsort(f_rms)[:n_q]
        spec = np.fft.rfft(frames, axis=1)
        mag = np.abs(spec)
        phase = np.angle(spec)
        noise_mag = np.median(mag[q_idx], axis=0, keepdims=True)
        clean_mag = np.maximum(mag - 1.4 * noise_mag, 0.08 * mag)
        clean_frames = np.fft.irfft(clean_mag * np.exp(1j * phase), n=n_fft, axis=1).astype(np.float32)
        out = np.zeros(x.size, dtype=np.float32)
        wsum = np.zeros(x.size, dtype=np.float32)
        for i in range(n_frames):
            out[i * hop : i * hop + n_fft] += clean_frames[i] * win
            wsum[i * hop : i * hop + n_fft] += win * win
        x = out / np.maximum(wsum, 1e-6)

    # Trim leading/trailing low-energy regions so clap bursts or long fan-noise
    # tails do not bury the actual phrase before SAPI decodes it.
    if x.size > n_fft * 4:
        hop_t = 256
        n_f = 1 + (x.size - n_fft) // hop_t
        e = np.array([
            float(np.sqrt(np.mean(x[i * hop_t : i * hop_t + n_fft] ** 2)))
            for i in range(n_f)
        ])
        e_max = float(np.max(e))
        if e_max > 1e-4:
            active = np.where(e >= max(e_max * 0.14, 0.008))[0]
            if active.size:
                i0 = max(0, int(active[0]) * hop_t - int(0.16 * sr))
                i1 = min(x.size, int(active[-1]) * hop_t + n_fft + int(0.18 * sr))
                if (i1 - i0) >= int(0.25 * sr):
                    x = x[i0:i1]

    pk = float(np.max(np.abs(x)))
    if pk > 1e-4:
        x = x * (0.70 / pk)

    # Clean short silence padding so SAPI sees crisp utterance boundaries
    pad = np.zeros(int(0.24 * sr), dtype=np.float32)
    x = np.concatenate([pad, x, pad])
    return np.clip(x * 32767.0, -32767, 32767).astype(np.int16)


# Persistent Windows SAPI recognizer script reading base64 WAV audio over stdin
# via MemoryStream (zero disk I/O after startup).
# Phrase-only grammars (no competing DictationGrammar): benchmarking showed
# DictationGrammar actively hijacks noisy/accented wake phrases into unrelated
# low-confidence text instead of matching the constrained wake grammars.
_SAPI_WORKER_PS = r"""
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

$rec.BabbleTimeout = [TimeSpan]::Zero
$rec.InitialSilenceTimeout = [TimeSpan]::Zero
$rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(450)
$rec.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(550)

$gCreator = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder((New-Object System.Speech.Recognition.Choices @(
    "hey pai wake up",
    "hey pi wake up",
    "hey pie wake up",
    "hey pay wake up",
    "hey p a i wake up",
    "hey ai wake up",
    "hey play wake up",
    "a pai wake up",
    "ok pai wake up",
    "hi pai wake up",
    "hey pai wake me up",
    "pai wake up",
    "hey bye wake up",
    "hey bai wake up"
)))))
$gCreator.Name = "creator"
$gCreator.Weight = 1.0

$gNormal = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder((New-Object System.Speech.Recognition.Choices @(
    "hey prosenjit",
    "hey prosonjit",
    "hey prasenjit",
    "hey prosanjit",
    "hey proshenjit",
    "hey proshanjit",
    "hey pro sen jit",
    "hey prosen jeet",
    "hey prasen jeet",
    "hi prosenjit"
)))))
$gNormal.Name = "normal"
$gNormal.Weight = 1.0

$rec.LoadGrammar($gCreator)
$rec.LoadGrammar($gNormal)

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
        if ($res) {
            @{
                ok = $true
                grammar = $res.Grammar.Name
                text = $res.Text
                conf = [math]::Round($res.Confidence, 4)
            } | ConvertTo-Json -Compress
        } else {
            @{ ok = $false; grammar = ""; text = ""; conf = 0.0 } | ConvertTo-Json -Compress
        }
    } catch {
        @{ ok = $false; error = $_.Exception.Message; grammar = ""; text = ""; conf = 0.0 } | ConvertTo-Json -Compress
    }
    [Console]::Out.Flush()
}
$rec.Dispose()
"""


def _subprocess_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _sapi_available() -> bool:
    """True when Windows System.Speech is available (no extra install needed)."""
    if sys.platform != "win32":
        return False
    probe = (
        "Add-Type -AssemblyName System.Speech; "
        "if ([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers().Count -gt 0) "
        "{ Write-Output 'OK' }"
    )
    try:
        enc = base64.b64encode(probe.encode("utf-16-le")).decode("ascii")
        p = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            timeout=5.0,
            creationflags=_subprocess_flags(),
        )
        return p.returncode == 0 and "OK" in (p.stdout or "")
    except Exception:
        return False


def is_installed() -> bool:
    """True if local wake detection backend (Windows SAPI or openwakeword) exists."""
    if sys.platform == "win32":
        return True
    try:
        import importlib.util
        return importlib.util.find_spec("openwakeword") is not None
    except Exception:
        return False


_CACHED_WINDOWS_READY: bool | None = None


def is_ready() -> bool:
    """Deterministic readiness check for the UI/settings toggle."""
    global _CACHED_WINDOWS_READY
    if sys.platform == "win32":
        if _CACHED_WINDOWS_READY is None:
            _CACHED_WINDOWS_READY = _sapi_available()
        return _CACHED_WINDOWS_READY
    if not is_installed():
        return False
    try:
        import openwakeword
        models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
        return models_dir.is_dir()
    except Exception:
        return False


def install_and_download(
    logger: Callable[[str], None] = print,
    notify: Callable[[str], None] | None = None,
) -> tuple[bool, str]:
    """Ensure wake dependencies/models are ready (immediate on Windows SAPI)."""
    _tell = notify or (lambda _msg: None)
    if sys.platform == "win32" and is_ready():
        msg = "Wake word engine ready (Creator: 'Hey PAI wake up' + 2 claps | Normal: 'Hey Prosenjit' + 3 claps)."
        logger(msg)
        _tell(msg)
        return True, msg

    try:
        if not is_installed():
            logger("Wake word: installing openwakeword…")
            _tell("Wake word: installing openwakeword…")
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "openwakeword"],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install failed: {tail[0][:160]}"

        _saved_streams: dict[str, object] = {}
        _devnull_files: list = []
        try:
            for _name in ("stdout", "stderr"):
                if getattr(sys, _name, None) is None:
                    _saved_streams[_name] = None
                    _f = open(os.devnull, "w", encoding="utf-8", errors="replace")
                    _devnull_files.append(_f)
                    setattr(sys, _name, _f)
            import openwakeword.utils as _u
            try:
                _u.download_models(["hey_jarvis"])
            except TypeError:
                _u.download_models()
        finally:
            for _name, _orig in _saved_streams.items():
                setattr(sys, _name, _orig)
            for _f in _devnull_files:
                try:
                    _f.close()
                except Exception:
                    pass
        return is_ready(), "Wake word engine ready."
    except Exception as e:
        return False, f"setup error: {e}"


def _pcm16_to_wav_b64(pcm: np.ndarray, sr: int = SAMPLE_RATE) -> str:
    arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(arr.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def match_wake_phrase(
    text: str,
    grammar: str = "",
    conf: float = 0.0,
    threshold: float = DEFAULT_THRESHOLD,
) -> str | None:
    """Classify recognized speech into 'creator', 'normal', or None.

    Uses SAPI's winning grammar directly when above threshold and falls back to
    fuzzy phonetic normalization against dictation output.
    """
    norm = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    norm = re.sub(r"\s+", " ", norm).strip()

    if grammar == "creator" and conf >= threshold:
        return "creator"
    if grammar == "normal" and conf >= threshold:
        return "normal"

    if not norm:
        return None

    if re.search(
        r"\b(hey|hi|ok|a)?\s*(pai|pi|pie|pay|play|ai|bye|bai|p\s*a\s*i)\s+wake(\s+me)?\s+up\b",
        norm,
    ):
        return "creator"

    if re.search(
        r"\b(hey|hi)\s+(prosenjit|prosonjit|prasenjit|prosanjit|proshenjit|proshanjit|pro\s*sen\s*j(?:it|eet))\b",
        norm,
    ):
        return "normal"

    m_greet = re.match(r"^(?:hey|hi)\s+(.+)$", norm)
    if m_greet:
        tail = m_greet.group(1).strip()
        if "wake" in tail:
            if SequenceMatcher(None, norm, "hey pai wake up").ratio() >= 0.76:
                return "creator"
        else:
            if SequenceMatcher(None, tail.replace(" ", ""), "prosenjit").ratio() >= 0.72:
                return "normal"

    return None


_HANNING_256 = np.hanning(_SUBFRAME_SAMPLES).astype(np.float32)


@dataclass
class _SubframeFeatures:
    t: float
    peak: float
    rms: float
    hi_ratio: float
    ultrahi_ratio: float
    speech_band_ratio: float


def _analyze_subframe(t: float, sub_float: np.ndarray) -> _SubframeFeatures:
    """Extract time and spectral features from a 16 ms (256-sample) PCM window."""
    peak = float(np.max(np.abs(sub_float)))
    rms = float(np.sqrt(np.mean(sub_float * sub_float) + 1e-12))

    spec = np.fft.rfft(sub_float * _HANNING_256)
    mag2 = (spec.real * spec.real) + (spec.imag * spec.imag)

    # At 16 kHz / 256 samples -> bin width 62.5 Hz:
    #   bins 1..7    = ~62..437 Hz   (voice F0 / table thump)
    #   bins 2..54   = ~125..3375 Hz (primary speech formants)
    #   bins 12..120 = ~750..7500 Hz (broadband clap crack)
    #   bins 32..120 = ~2000..7500 Hz (high transient energy)
    total_e = float(np.sum(mag2[1:])) + 1e-12
    low_e = float(np.sum(mag2[1:8]))
    speech_e = float(np.sum(mag2[2:min(55, mag2.size)]))
    hi_e = float(np.sum(mag2[12:min(121, mag2.size)]))
    ultrahi_e = float(np.sum(mag2[32:min(121, mag2.size)]))

    hi_ratio = hi_e / (low_e + hi_e + 1e-12)
    ultrahi_ratio = ultrahi_e / total_e
    speech_band_ratio = speech_e / total_e

    return _SubframeFeatures(
        t=t,
        peak=peak,
        rms=rms,
        hi_ratio=hi_ratio,
        ultrahi_ratio=ultrahi_ratio,
        speech_band_ratio=speech_band_ratio,
    )


class _SapiPhraseWorker:
    """Persistent background PowerShell SAPI Grammar worker (zero temp files)."""

    def __init__(self, logger: Callable[[str], None] = print):
        self._logger = logger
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
                enc = base64.b64encode(_SAPI_WORKER_PS.encode("utf-16-le")).decode("ascii")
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
                self._logger(f"Wake word SAPI worker did not signal READY (got {ready!r}).")
                self._stop_locked()
                return False
            except Exception as e:
                self._logger(f"Wake word SAPI worker start error: {e}")
                self._stop_locked()
                return False

    def recognize(self, pcm_int16: np.ndarray, sr: int = SAMPLE_RATE) -> dict | None:
        wav_b64 = _pcm16_to_wav_b64(pcm_int16, sr=sr)
        if not self._ready:
            if not self.start():
                return None

        with self._lock:
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(wav_b64 + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline().strip()
                if not line:
                    return None
                return json.loads(line)
            except Exception as e:
                self._logger(f"Wake word SAPI query error: {e}")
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


class WakeWordDetector:
    """Listens locally while PAI sleeps for role-specific phrase + hand-clap triggers.

    Triggers:
      • creator: "Hey PAI wake up" + 2 hand claps (in either order)
      • normal : "Hey Prosenjit"   + 3 hand claps (in either order)
    """

    def __init__(
        self,
        on_detect: Callable[[], None] | None = None,
        on_wake_event: Callable[[dict], None] | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        logger: Callable[[str], None] = print,
        notify: Callable[[str], None] | None = None,
    ):
        self._on_detect = on_detect
        self._on_wake_event = on_wake_event
        self._threshold = float(threshold)
        self._logger = logger
        self._notify = notify or (lambda _msg: None)

        self._queue: queue.Queue = queue.Queue(maxsize=256)
        self._thread: threading.Thread | None = None
        self._asr_queue: queue.Queue = queue.Queue(maxsize=8)
        self._asr_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._running = False
        self._ready = False

        self._sapi = _SapiPhraseWorker(logger=logger)
        self._sub_remainder = np.zeros(0, dtype=np.int16)

        # Sample-accurate timeline (seconds)
        self._t = 0.0
        self._noise_rms = 0.004
        self._history: deque[_SubframeFeatures] = deque(maxlen=12)  # ~192 ms history
        self._impulse: dict | None = None  # pending transient candidate awaiting decay verify

        # Clap burst tracker
        self._last_clap_ts = -10.0
        self._burst_claps: list[float] = []
        self._pending_claps: dict | None = None      # {"count": int, "at": float}

        # Utterance segmenter
        self._preroll: deque[np.ndarray] = deque(
            maxlen=max(1, int(round(_SPEECH_PREROLL_SECS / _SUBFRAME_SECS)))
        )
        self._speech_active = False
        self._speech_frames: list[np.ndarray] = []
        self._speech_voiced_secs = 0.0
        self._speech_silence_secs = 0.0
        self._pending_phrase: dict | None = None     # {"role": str, "text": str, "conf": float, "at": float, "audio": np.ndarray}

        self._last_fire_ts = -10.0

    def start(self) -> bool:
        """Start the persistent SAPI recognizer and background processing thread."""
        if self._running:
            return True
        if sys.platform == "win32":
            if not self._sapi.start():
                self._logger("Wake word: SAPI recognizer failed to start.")
                self._notify("Wake word unavailable — use the WAKE NOW button.")
                return False
        self._running = True
        self._ready = True
        self._asr_thread = threading.Thread(
            target=self._asr_loop, daemon=True, name="WakeWordASR"
        )
        self._asr_thread.start()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="WakeWordThread"
        )
        self._thread.start()
        self._logger(
            "Wake word: listening for Creator ('Hey PAI wake up' + 2 claps) "
            "or Normal User ('Hey Prosenjit' + 3 claps)."
        )
        return True

    def stop(self) -> None:
        self._running = False
        for q in (self._queue, self._asr_queue):
            try:
                q.put_nowait(None)
            except Exception:
                pass
        self._sapi.stop()
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    def reset_state(self) -> None:
        """Clear pending clap/phrase buffers (called right when PAI wakes/sleeps)."""
        self._drain()
        self._drain_queue(self._asr_queue)
        with self._state_lock:
            self._burst_claps.clear()
            self._pending_claps = None
            self._pending_phrase = None
            self._impulse = None
            self._history.clear()
            self._speech_frames.clear()
            self._speech_active = False
            self._speech_voiced_secs = 0.0
            self._speech_silence_secs = 0.0
            self._sub_remainder = np.zeros(0, dtype=np.int16)

    def feed(self, frame_int16) -> None:
        """Non-blocking mic callback entry point (copies & queues raw PCM16)."""
        if not self._running:
            return
        try:
            arr = np.asarray(frame_int16, dtype=np.int16)
            data = arr[:, 0].copy() if arr.ndim > 1 else arr.reshape(-1).copy()
            self._queue.put_nowait(data)
        except queue.Full:
            pass
        except Exception:
            pass

    def process_pcm_sync(self, frame_int16) -> list[dict]:
        """Synchronously process a PCM16 chunk (useful for deterministic unit tests)."""
        fired: list[dict] = []
        orig_evt = self._on_wake_event
        orig_det = self._on_detect

        def _cap(ev: dict):
            fired.append(ev)
            if orig_evt:
                orig_evt(ev)
            elif orig_det:
                orig_det()

        self._on_wake_event = _cap
        try:
            arr = np.asarray(frame_int16, dtype=np.int16).reshape(-1)
            self._process_pcm_block(arr)
        finally:
            self._on_wake_event = orig_evt
            self._on_detect = orig_det
        return fired

    def _loop(self) -> None:
        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running:
                    break
                self._process_pcm_block(np.asarray(frame, dtype=np.int16).reshape(-1))
            except Exception as e:
                self._logger(f"Wake word error: {e}")

    def _process_pcm_block(self, pcm: np.ndarray) -> None:
        if pcm.size == 0:
            return
        if self._sub_remainder.size:
            pcm = np.concatenate([self._sub_remainder, pcm])

        n_full = pcm.size // _SUBFRAME_SAMPLES
        rem = pcm.size % _SUBFRAME_SAMPLES
        self._sub_remainder = (
            pcm[n_full * _SUBFRAME_SAMPLES:].copy() if rem else np.zeros(0, dtype=np.int16)
        )

        for i in range(n_full):
            sub = pcm[i * _SUBFRAME_SAMPLES : (i + 1) * _SUBFRAME_SAMPLES]
            self._process_subframe(sub)

    def _process_subframe(self, sub_i16: np.ndarray) -> None:
        self._t += _SUBFRAME_SECS
        now = self._t
        sub_f = sub_i16.astype(np.float32) / 32768.0
        feat = _analyze_subframe(now, sub_f)

        # Asymmetric noise floor tracker: follows quiet floor down quickly and
        # creeps up slowly only during non-speech frames so steady laptop fan
        # noise never pushes speech_thresh above normal conversational volume.
        if not self._speech_active:
            if feat.rms < self._noise_rms:
                self._noise_rms = 0.85 * self._noise_rms + 0.15 * max(0.0015, feat.rms)
            elif feat.rms < min(0.018, self._noise_rms * 2.0 + 0.005):
                self._noise_rms = 0.96 * self._noise_rms + 0.04 * feat.rms

        # ── 1. Impulse-envelope clap detection (verified after 96 ms decay) ──
        self._update_impulse_tracker(now, feat)
        self._history.append(feat)

        if (
            self._burst_claps
            and self._impulse is None
            and (now - self._burst_claps[-1]) >= _CLAP_SETTLE_SECS
        ):
            count = len(self._burst_claps)
            last_at = self._burst_claps[-1]
            self._burst_claps.clear()
            self._on_clap_burst_settled(count, last_at)

        # ── 2. Audio utterance segmentation (broadband speech energy) ────────
        # Never zero out frames for an unverified impulse candidate: loud speech
        # attacks ("H", "P", "T", "K") open _impulse while tracking, and muting
        # them destroys syllables before SAPI decodes the phrase.
        recent_clap = (now - self._last_clap_ts) <= 0.08
        speech_thresh = max(0.011, min(0.026, self._noise_rms * 2.1))
        is_speech_frame = (
            not recent_clap
            and feat.rms >= speech_thresh
            and (feat.speech_band_ratio >= 0.20 or feat.hi_ratio < 0.80)
        )

        if is_speech_frame:
            if not self._speech_active:
                self._speech_active = True
                self._speech_frames = list(self._preroll)
                self._speech_voiced_secs = 0.0
                self._speech_silence_secs = 0.0
            self._speech_frames.append(sub_i16.copy())
            self._speech_voiced_secs += _SUBFRAME_SECS
            self._speech_silence_secs = 0.0
        elif self._speech_active:
            self._speech_frames.append(sub_i16.copy())
            self._speech_silence_secs += _SUBFRAME_SECS
            total_secs = len(self._speech_frames) * _SUBFRAME_SECS
            if (
                self._speech_silence_secs >= _SPEECH_HANGOVER_SECS
                or total_secs >= _SPEECH_MAX_UTTERANCE_SECS
            ):
                self._finalize_speech_utterance(now)
        else:
            self._preroll.append(sub_i16.copy())

        with self._state_lock:
            if self._pending_claps and (now - self._pending_claps["at"]) > _PAIR_WINDOW_SECS:
                self._pending_claps = None
            if self._pending_phrase and (now - self._pending_phrase["at"]) > _PAIR_WINDOW_SECS:
                self._pending_phrase = None

    def _update_impulse_tracker(self, now: float, feat: _SubframeFeatures) -> None:
        """Track sharp impulsive attacks and confirm hand claps via rapid decay.

        Tuned for real laptop microphone arrays (lower far-field peaks, gentle
        high-frequency rolloff, and short room reverberation) while still
        rejecting sustained vowels, hums, and low-frequency thumps.
        """
        if self._impulse is None:
            if (now - self._last_clap_ts) < _CLAP_MIN_GAP_SECS:
                return
            # Start tracking on any sharp amplitude jump; verify spectral clap
            # signature across the full 36 ms attack window so a transient that
            # straddles a 16 ms subframe boundary never poisons its own pre_rms.
            if feat.peak >= 0.045 and feat.rms >= max(0.012, self._noise_rms * 3.2):
                prev = list(self._history)[-3:]
                pre_rms = max([f.rms for f in prev], default=0.002)
                if feat.rms < max(0.013, pre_rms * 2.0):
                    return
                self._impulse = {
                    "start_t": now,
                    "peak_t": now,
                    "peak": feat.peak,
                    "peak_rms": feat.rms,
                    "peak_hi": feat.hi_ratio,
                    "peak_uhi": feat.ultrahi_ratio,
                    "pre_rms": pre_rms,
                    "post_samples": [],
                }
            return

        imp = self._impulse
        elapsed_from_peak = now - imp["peak_t"]

        # Track higher peak and spectral peak across the 36 ms attack window
        if elapsed_from_peak <= 0.036:
            imp["peak_hi"] = max(imp["peak_hi"], feat.hi_ratio)
            imp["peak_uhi"] = max(imp["peak_uhi"], feat.ultrahi_ratio)
            if feat.rms > imp["peak_rms"]:
                imp["peak_t"] = now
                imp["peak"] = max(imp["peak"], feat.peak)
                imp["peak_rms"] = feat.rms
                imp["post_samples"].clear()
                return

        if 0.048 <= elapsed_from_peak <= _IMPULSE_VERIFY_SECS:
            imp["post_samples"].append(feat.rms)

        if elapsed_from_peak >= _IMPULSE_VERIFY_SECS:
            post_vals = imp["post_samples"]
            post_rms = float(np.mean(post_vals)) if post_vals else feat.rms
            self._impulse = None

            # Verify sharp pre-jump + rapid decay (rejects sustained vowels/fricatives)
            decay_ratio = post_rms / (imp["peak_rms"] + 1e-6)
            attack_ratio = imp["peak_rms"] / (imp["pre_rms"] + 1e-6)
            if (
                decay_ratio <= 0.60
                and attack_ratio >= 2.2
                and imp["peak_hi"] >= 0.34
                and imp["peak_uhi"] >= 0.10
            ):
                clap_t = imp["peak_t"]
                if (clap_t - self._last_clap_ts) >= _CLAP_MIN_GAP_SECS:
                    if self._burst_claps and (clap_t - self._burst_claps[-1]) > _CLAP_MAX_GAP_SECS:
                        self._burst_claps.clear()
                    self._burst_claps.append(clap_t)
                    self._last_clap_ts = clap_t

    def _asr_loop(self) -> None:
        while self._running:
            try:
                job = self._asr_queue.get()
                if job is None or not self._running:
                    break
                audio, utter_t = job
                self._recognize_utterance(audio, utter_t)
            except Exception as e:
                self._logger(f"Wake word ASR error: {e}")

    def _finalize_speech_utterance(self, now: float) -> None:
        frames = self._speech_frames
        voiced_secs = self._speech_voiced_secs
        self._speech_frames = []
        self._speech_active = False
        self._speech_voiced_secs = 0.0
        self._speech_silence_secs = 0.0

        if voiced_secs < _SPEECH_MIN_VOICED_SECS or not frames:
            return

        audio = np.concatenate(frames)
        if float(np.sqrt(np.mean((audio.astype(np.float32) / 32768.0) ** 2))) < 0.006:
            return

        # In live threaded mode, offload blocking SAPI decode so the 16 ms clap
        # detector keeps running smoothly while speech is being transcribed.
        if self._asr_thread is not None and self._running:
            try:
                self._asr_queue.put_nowait((audio, now))
            except queue.Full:
                pass
            return

        self._recognize_utterance(audio, now)

    def _recognize_utterance(self, audio: np.ndarray, now: float) -> None:
        raw_rms = float(np.sqrt(np.mean((audio.astype(np.float32) / 32768.0) ** 2)))
        cleaned = _clean_speech_for_sapi(audio, sr=SAMPLE_RATE)
        res = self._sapi.recognize(cleaned, sr=SAMPLE_RATE)
        if not res:
            self._logger(f"Speech check ({audio.size / SAMPLE_RATE:.2f}s, rms={raw_rms:.3f}): no SAPI response")
            return

        if res.get("error"):
            self._logger(f"SAPI error: {res.get('error')}")
            return

        grammar = str(res.get("grammar") or "")
        text = str(res.get("text") or "").strip()
        conf = float(res.get("conf") or 0.0)
        role = match_wake_phrase(text, grammar=grammar, conf=conf, threshold=self._threshold)
        if role is None:
            self._logger(
                f"Speech ignored ({audio.size / SAMPLE_RATE:.2f}s, rms={raw_rms:.3f}): "
                f"grammar={grammar!r} text={text!r} conf={conf:.2f}"
            )
            return

        self._logger(f"Phrase matched: role={role} text='{text}' conf={conf:.2f} (rms={raw_rms:.3f})")
        matched_now = False
        notify_msg = None
        event = None
        with self._state_lock:
            self._pending_phrase = {
                "role": role,
                "text": text,
                "conf": conf,
                "at": now,
                "audio": audio,
            }
            matched_now, event, notify_msg = self._pop_pair_if_ready(now)
            if not matched_now and not notify_msg and not self._pending_claps:
                rule = WAKE_RULES[role]
                notify_msg = (
                    f"Wake: '{rule['phrase']}' heard — clap {rule['required_claps']} times to wake."
                )
        if notify_msg:
            self._notify(notify_msg)
        if event is not None:
            self._emit_wake_event(event)

    def _on_clap_burst_settled(self, count: int, at_ts: float) -> None:
        self._logger(f"Clap burst settled: count={count}")
        if count not in (2, 3):
            return
        matched_now = False
        notify_msg = None
        event = None
        with self._state_lock:
            self._pending_claps = {"count": count, "at": at_ts}
            matched_now, event, notify_msg = self._pop_pair_if_ready(at_ts)
            if not matched_now and not notify_msg and not self._pending_phrase:
                role_hint = "creator" if count == 2 else "normal"
                rule = WAKE_RULES[role_hint]
                notify_msg = (
                    f"Wake: {count} claps heard — say '{rule['phrase']}' to wake."
                )
        if notify_msg:
            self._notify(notify_msg)
        if event is not None:
            self._emit_wake_event(event)

    def _pop_pair_if_ready(self, now: float) -> tuple[bool, dict | None, str | None]:
        """Must be called with ``self._state_lock`` held."""
        if not self._pending_phrase or not self._pending_claps:
            return False, None, None

        p = self._pending_phrase
        c = self._pending_claps
        if abs(p["at"] - c["at"]) > _PAIR_WINDOW_SECS:
            return False, None, None
        if (now - self._last_fire_ts) < _FIRE_COOLDOWN_SECS:
            return False, None, None

        role = p["role"]
        required_claps = WAKE_RULES[role]["required_claps"]
        if c["count"] != required_claps:
            return (
                False,
                None,
                f"Wake: '{WAKE_RULES[role]['phrase']}' needs {required_claps} claps "
                f"(heard {c['count']}).",
            )

        self._last_fire_ts = now
        self._pending_phrase = None
        self._pending_claps = None
        self._drain()

        event = {
            "role": role,
            "label": WAKE_RULES[role]["label"],
            "phrase": WAKE_RULES[role]["phrase"],
            "recognized_text": p["text"],
            "confidence": p["conf"],
            "claps": c["count"],
            "audio": p["audio"],
        }
        return True, event, None

    def _emit_wake_event(self, event: dict) -> None:
        self._logger(
            f"WAKE FIRED: role={event['role']} phrase='{event['recognized_text']}' claps={event['claps']}"
        )
        try:
            if self._on_wake_event is not None:
                self._on_wake_event(event)
            elif self._on_detect is not None:
                self._on_detect()
        except Exception as e:
            self._logger(f"Wake word: callback error — {e}")

    @staticmethod
    def _drain_queue(q: queue.Queue) -> None:
        try:
            while True:
                q.get_nowait()
        except Exception:
            pass

    def _drain(self) -> None:
        self._drain_queue(self._queue)
