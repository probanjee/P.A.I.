"""Role-based local voice wake detection for PAI (no claps required).

Supported wake triggers (voice-only, 100% local & offline on Windows):
  • Creator     : "Hey PAI"
  • Normal User : "Hey Prosenjit"

Design goals:
  • Zero latency on the real-time audio callback thread: feed() only copies and
    enqueues 16 kHz int16 blocks; utterance segmentation and phrase recognition
    run strictly inside WakeWordDetector's background threads.
  • 100% local & offline on Windows via a persistent in-RAM SpeechRecognitionEngine
    (System.Speech) worker.
  • Zero audio leaks while sleeping: nothing is sent to Gemini Live until a valid
    role phrase wakes PAI.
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
_FIRE_COOLDOWN_SECS = 2.0        # suppress duplicate fires right after waking

_SPEECH_PREROLL_SECS = 0.50
_SPEECH_HANGOVER_SECS = 0.42
_SPEECH_MIN_VOICED_SECS = 0.16
_SPEECH_MAX_UTTERANCE_SECS = 3.80


WAKE_RULES: dict[str, dict] = {
    "creator": {
        "role": "creator",
        "label": "Creator",
        "phrase": "Hey PAI",
        "variants": (
            "hey pai",
            "hey pi",
            "hey pie",
            "hey pay",
            "hey p a i",
            "hey pai wake up",
            "hey pi wake up",
            "hey pie wake up",
            "hey pay wake up",
            "hey p a i wake up",
            "hey pai wake me up",
            "pai wake up",
            "hi pai",
            "ok pai",
        ),
    },
    "normal": {
        "role": "normal",
        "label": "Normal User",
        "phrase": "Hey Prosenjit",
        "variants": (
            "hey prosenjit",
            "hey prosonjit",
            "hey prasenjit",
            "hey prosanjit",
            "hey proshenjit",
            "hey proshanjit",
            "hey pro sen jit",
            "hey pro sun jit",
            "hey pro shon jit",
            "hey pro san jit",
            "hey prosen jeet",
            "hey prasen jeet",
            "hi prosenjit",
            "hey prosenjit wake up",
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


def _prepare_raw_for_sapi(pcm_int16: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Lightly condition captured mic audio for SAPI without step-edge padding.

    The segmented utterance already starts with 0.50 s of continuous ambient
    preroll and ends with 0.42 s of trailing overhang. Prepending digital zeros
    creates an abrupt 0 -> noise step that makes Windows SAPI hallucinate filler
    words or fail endpointing; keeping the continuous ambient buffer intact while
    gently boosting quiet microphones yields the highest recognition confidence.
    """
    x = np.asarray(pcm_int16, dtype=np.float32).reshape(-1) / 32768.0
    if x.size == 0:
        return np.zeros(0, dtype=np.int16)
    x = x - float(np.mean(x))

    # Clear short ambient floor noise gently (do not over-amplify room fan noise).
    pk = float(np.max(np.abs(x)))
    if pk > 1e-4 and pk < 0.06:
        gain = min(12.0, 0.22 / pk)
        x = x * gain
    return np.clip(x * 32767.0, -32767, 32767).astype(np.int16)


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

    # Taper ends smoothly before padding so residual noise never forms a hard step edge
    taper = min(int(0.02 * sr), x.size // 4)
    if taper > 1:
        ramp = np.linspace(0.0, 1.0, taper, dtype=np.float32)
        x[:taper] *= ramp
        x[-taper:] *= ramp[::-1]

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

$optPrefix = New-Object System.Speech.Recognition.Choices @(
    "um", "uh", "ah", "ok", "okay", "please"
)
$optSuffix = New-Object System.Speech.Recognition.Choices @(
    "please", "wake up", "wake me up", "listen", "listen to me",
    "are you there"
)

$cCreatorExact = New-Object System.Speech.Recognition.Choices @(
    "hey pai",
    "hey pi",
    "hey pie",
    "hey pay",
    "hey p a i",
    "hey ai",
    "ok pai",
    "hi pai",
    "hey pai wake up",
    "hey pi wake up",
    "hey pie wake up",
    "hey pay wake up",
    "hey p a i wake up",
    "hey ai wake up",
    "ok pai wake up",
    "hi pai wake up",
    "hey pai wake me up",
    "pai wake up"
)
$gCreator = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder $cCreatorExact))
$gCreator.Name = "creator"
$gCreator.Priority = 10
$gCreator.Weight = 1.0

$cCreatorWrap = New-Object System.Speech.Recognition.Choices @(
    "hey pai",
    "hey p a i",
    "hey pai wake up",
    "hey pai wake me up",
    "pai wake up"
)
$gbCreatorWrap = New-Object System.Speech.Recognition.GrammarBuilder
$gbCreatorWrap.Append($optPrefix, 0, 1)
$gbCreatorWrap.Append($cCreatorWrap)
$gbCreatorWrap.Append($optSuffix, 0, 1)
$gCreatorWrap = New-Object System.Speech.Recognition.Grammar($gbCreatorWrap)
$gCreatorWrap.Name = "creator_wrap"
$gCreatorWrap.Priority = 4
$gCreatorWrap.Weight = 0.85

$cNormalExact = New-Object System.Speech.Recognition.Choices @(
    "hey prosenjit",
    "hey prosonjit",
    "hey prasenjit",
    "hey prosanjit",
    "hey proshenjit",
    "hey proshanjit",
    "hey pro sen jit",
    "hey pro sun jit",
    "hey pro shon jit",
    "hey pro san jit",
    "hey prosen jeet",
    "hey prasen jeet",
    "hi prosenjit",
    "hey prosenjit wake up"
)
$gNormal = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder $cNormalExact))
$gNormal.Name = "normal"
$gNormal.Priority = 10
$gNormal.Weight = 1.0

$cNormalWrap = New-Object System.Speech.Recognition.Choices @(
    "hey prosenjit",
    "hey prosonjit",
    "hey prasenjit",
    "hey prosanjit",
    "hey proshenjit",
    "hey proshanjit",
    "hey pro sen jit",
    "hey pro sun jit",
    "hey pro shon jit",
    "hey pro san jit",
    "hey prosen jeet",
    "hey prasen jeet",
    "hey prosenjit wake up"
)
$gbNormalWrap = New-Object System.Speech.Recognition.GrammarBuilder
$gbNormalWrap.Append($optPrefix, 0, 1)
$gbNormalWrap.Append($cNormalWrap)
$gbNormalWrap.Append($optSuffix, 0, 1)
$gNormalWrap = New-Object System.Speech.Recognition.Grammar($gbNormalWrap)
$gNormalWrap.Name = "normal_wrap"
$gNormalWrap.Priority = 4
$gNormalWrap.Weight = 0.85

# Competing common-speech / noise grammar so casual non-wake remarks do not
# get forced onto the closest sounding wake token.
$cIgnore = New-Object System.Speech.Recognition.Choices @(
    "what time is it", "what is the weather today", "turn on the lights",
    "hello world", "hey guy", "hey my friend", "hi everyone",
    "okay everyone lets go", "okay I think so", "I think so",
    "good morning", "how are you", "never mind",
    "excuse me", "thank you", "bye", "good bye", "goodbye", "hey bye",
    "bye bye", "yes", "no", "okay", "ok", "hello"
)
$gIgnore = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder $cIgnore))
$gIgnore.Name = "ignore"
$gIgnore.Priority = 2
$gIgnore.Weight = 0.85

$rec.LoadGrammar($gCreator)
$rec.LoadGrammar($gCreatorWrap)
$rec.LoadGrammar($gNormal)
$rec.LoadGrammar($gNormalWrap)
$rec.LoadGrammar($gIgnore)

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
        msg = "Wake word engine ready (Creator: 'Hey PAI' | Normal: 'Hey Prosenjit')."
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
    if grammar == "ignore":
        return None

    norm = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    norm = re.sub(r"\s+", " ", norm).strip()

    if grammar == "creator":
        return "creator" if conf >= threshold else None
    if grammar == "creator_wrap":
        return "creator" if conf >= max(threshold, 0.72) else None
    if grammar == "normal":
        return "normal" if conf >= threshold else None
    if grammar == "normal_wrap":
        return "normal" if conf >= max(threshold, 0.65) else None

    if not norm:
        return None

    if re.search(
        r"\b(hey|hi|ok|a)?\s*(pai|pi|pie|pay|p\s*a\s*i)(\s+wake(\s+me)?\s+up)?\b",
        norm,
    ):
        # Require greeting prefix unless "wake up" is present to reduce false triggers
        if re.search(r"\b(hey|hi|ok)\s+(pai|pi|pie|pay|p\s*a\s*i)\b", norm) or "wake" in norm:
            return "creator"

    if re.search(
        r"\b(hey|hi)\s+(prosenjit|prosonjit|prasenjit|prosanjit|proshenjit|proshanjit|pro\s*(?:sen|sun|shon|san)\s*j(?:it|eet))(\s+wake\s+up)?\b",
        norm,
    ):
        return "normal"

    m_greet = re.match(r"^(?:hey|hi|ok)\s+(.+)$", norm)
    if m_greet:
        tail = m_greet.group(1).strip()
        if "wake" in tail:
            if SequenceMatcher(None, norm, "hey pai wake up").ratio() >= 0.76:
                return "creator"
        elif SequenceMatcher(None, tail.replace(" ", ""), "pai").ratio() >= 0.78:
            return "creator"
        elif SequenceMatcher(None, tail.replace(" ", ""), "prosenjit").ratio() >= 0.72:
            return "normal"

    return None


_STANDBY_PHRASE_RE = re.compile(
    r"^(?:(?:hey|ok|okay|hi|well)\s+)?"
    r"(?:(?:pai|pi|pie|p\s*a\s*i|prosenjit|prosonjit|prasenjit)\s+)?"
    r"(?:please\s+)?"
    r"(?:"
    r"go\s+(?:to\s+|on\s+|into\s+)?stand\s*by(?:\s+mode)?"
    r"|enter\s+stand\s*by(?:\s+mode)?"
    r"|stand\s*by(?:\s+mode|\s+now)?"
    r"|(?:go\s+(?:to\s+)?|enter\s+)sleep(?:\s+mode)?"
    r"|sleep\s+mode"
    r"|(?:go\s+|enter\s+)?dormant(?:\s+mode)?"
    r"|pause\s+(?:the\s+)?(?:interaction|conversation|listening)"
    r"|stop\s+(?:the\s+)?(?:interaction|listening|talking)"
    r")"
    r"(?:\s+(?:please|now|sir))?$"
)

_EXPLICIT_SHUTDOWN_RE = re.compile(
    r"\b(?:"
    r"shut\s*down|shutdown|power\s*off|terminate|"
    r"(?:exit|quit)\s*(?:pai|prosenjit|app|application|program|completely|now)?|"
    r"close\s+(?:the\s+)?(?:app|application|program|window|pai|prosenjit|yourself)"
    r")\b"
)

_STANDBY_HINT_RE = re.compile(
    r"\b(?:stand\s*by|sleep|dormant|pause|stop\s+(?:listening|talking|interaction|the\s+interaction))\b"
)


def is_standby_phrase(text: str) -> bool:
    """Return True if *text* commands entering dormant sleep / standby mode."""
    norm = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return False
    return bool(_STANDBY_PHRASE_RE.match(norm))


def is_explicit_shutdown_phrase(text: str) -> bool:
    """Return True ONLY when *text* explicitly asks to close/exit/shut down the app process.

    Requests to standby, sleep, go dormant, pause, or stop listening/interacting
    return False so PAI never exits accidentally instead of sleeping.
    """
    norm = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm or _STANDBY_HINT_RE.search(norm) or _STANDBY_PHRASE_RE.match(norm):
        return False
    return bool(_EXPLICIT_SHUTDOWN_RE.search(norm))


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
                proc.stdin.close()
        except Exception:
            pass
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=0.5)
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()


class WakeWordDetector:
    """Listens locally while PAI sleeps for role-specific voice wake phrases.

    Triggers (voice-only, no claps):
      • creator: "Hey PAI"
      • normal : "Hey Prosenjit"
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
        self._noise_rms = 0.0022

        # Utterance segmenter
        self._preroll: deque[np.ndarray] = deque(
            maxlen=max(1, int(round(_SPEECH_PREROLL_SECS / _SUBFRAME_SECS)))
        )
        self._speech_active = False
        self._speech_frames: list[np.ndarray] = []
        self._speech_voiced_secs = 0.0
        self._speech_silence_secs = 0.0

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
            "Wake word: listening for Creator ('Hey PAI') "
            "or Normal User ('Hey Prosenjit')."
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
        """Clear pending speech buffers (called right when PAI wakes/sleeps)."""
        self._drain()
        self._drain_queue(self._asr_queue)
        with self._state_lock:
            self._speech_frames.clear()
            self._speech_active = False
            self._speech_voiced_secs = 0.0
            self._speech_silence_secs = 0.0
            self._sub_remainder = np.zeros(0, dtype=np.int16)

    def feed(self, frame_int16, sr: int = SAMPLE_RATE) -> None:
        """Non-blocking mic callback entry point (copies & queues raw PCM16)."""
        if not self._running:
            return
        try:
            arr = np.asarray(frame_int16, dtype=np.int16)
            data = arr[:, 0].copy() if arr.ndim > 1 else arr.reshape(-1).copy()
            if sr and int(sr) != SAMPLE_RATE and data.size >= 2:
                n_out = max(1, int(round(data.size * (float(SAMPLE_RATE) / float(sr)))))
                xp = np.linspace(0.0, 1.0, num=data.size, endpoint=False)
                xq = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
                data = np.clip(
                    np.interp(xq, xp, data.astype(np.float32)), -32767, 32767
                ).astype(np.int16)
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
                self._noise_rms = 0.85 * self._noise_rms + 0.15 * max(0.0008, feat.rms)
            elif feat.rms < min(0.016, self._noise_rms * 2.0 + 0.004):
                self._noise_rms = 0.96 * self._noise_rms + 0.04 * feat.rms

        # Utterance segmentation (broadband speech energy — works across quiet & normal mics)
        speech_thresh = max(0.0042, min(0.022, self._noise_rms * 2.25))
        is_speech_frame = (
            feat.rms >= speech_thresh
            and (
                feat.speech_band_ratio >= 0.14
                or feat.hi_ratio < 0.86
                or feat.rms >= max(0.0060, self._noise_rms * 3.0)
            )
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
        if float(np.sqrt(np.mean((audio.astype(np.float32) / 32768.0) ** 2))) < 0.0022:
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

        # Dual-pass SAPI recognition: try peak-normalized raw PCM first (preserves
        # natural fast/accented formants), then fall back to denoised PCM if raw
        # failed or was rejected by noise.
        candidates = (
            ("raw", _prepare_raw_for_sapi(audio, sr=SAMPLE_RATE)),
            ("clean", _clean_speech_for_sapi(audio, sr=SAMPLE_RATE)),
        )
        best_match: tuple[str, str, float, str] | None = None
        last_diag = ("", "", 0.0, "")

        for pass_name, pcm_cand in candidates:
            res = self._sapi.recognize(pcm_cand, sr=SAMPLE_RATE)
            if not res:
                continue
            if res.get("error"):
                self._logger(f"SAPI error ({pass_name}): {res.get('error')}")
                continue
            grammar = str(res.get("grammar") or "")
            text = str(res.get("text") or "").strip()
            conf = float(res.get("conf") or 0.0)
            last_diag = (pass_name, grammar, conf, text)
            role = match_wake_phrase(text, grammar=grammar, conf=conf, threshold=self._threshold)
            if role is not None:
                best_match = (role, text, conf, pass_name)
                break

        if best_match is None:
            p_name, g_name, c_val, t_val = last_diag
            if p_name:
                self._logger(
                    f"Speech ignored ({audio.size / SAMPLE_RATE:.2f}s, rms={raw_rms:.3f}, {p_name}): "
                    f"grammar={g_name!r} text={t_val!r} conf={c_val:.2f}"
                )
            else:
                self._logger(f"Speech check ({audio.size / SAMPLE_RATE:.2f}s, rms={raw_rms:.3f}): no SAPI response")
            return

        role, text, conf, pass_name = best_match
        self._logger(f"Phrase matched ({pass_name}): role={role} text='{text}' conf={conf:.2f} (rms={raw_rms:.3f})")
        event = None
        with self._state_lock:
            if (now - self._last_fire_ts) >= _FIRE_COOLDOWN_SECS:
                self._last_fire_ts = now
                event = {
                    "role": role,
                    "label": WAKE_RULES[role]["label"],
                    "phrase": WAKE_RULES[role]["phrase"],
                    "recognized_text": text,
                    "confidence": conf,
                    "audio": audio,
                }
        if event is not None:
            self._drain()
            self._emit_wake_event(event)

    def _emit_wake_event(self, event: dict) -> None:
        self._logger(
            f"WAKE FIRED: role={event['role']} phrase='{event['recognized_text']}'"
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
