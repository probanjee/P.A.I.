"""Live emotion state & facial expression mapping for PAI."""
from __future__ import annotations

import re
import threading
import time

EMOTIONS: tuple[str, ...] = (
    "calm",
    "happy",
    "curious",
    "focused",
    "concerned",
    "excited",
    "playful",
)

# (brow_offset, lid_offset, lip_wide_offset, sway_mult)
_EXPRESSION_MAP: dict[str, tuple[float, float, float, float]] = {
    "calm":      (0.00,  0.00,  0.00, 1.00),
    "happy":     (0.28, -0.05,  0.48, 1.15),
    "curious":   (0.38,  0.08,  0.05, 1.08),
    "focused":   (-0.24, -0.04, -0.06, 0.86),
    "concerned": (-0.30,  0.05, -0.22, 0.82),
    "excited":   (0.48,  0.14,  0.38, 1.32),
    "playful":   (0.22, -0.06,  0.36, 1.18),
}


def face_params(emotion: str, intensity: float = 0.85) -> tuple[float, float, float, float]:
    """Return (brow_offset, lid_offset, lip_wide_offset, sway_mult) scaled by intensity."""
    e = (emotion or "calm").strip().lower()
    b, l, w, s = _EXPRESSION_MAP.get(e, _EXPRESSION_MAP["calm"])
    k = max(0.0, min(1.0, float(intensity)))
    return b * k, l * k, w * k, 1.0 + (s - 1.0) * k


def infer_emotion_from_text(text: str) -> tuple[str, float]:
    """Lightweight local tone detector for PAI's live facial & HUD emotion."""
    t = (text or "").strip().lower()
    if not t:
        return "calm", 0.5

    if any(k in t for k in ("error", "failed", "warning", "blocked", "careful", "sorry", "unfortunately", "crash", "risk", "problem")):
        return "concerned", 0.85
    if any(k in t for k in ("awesome", "brilliant", "breakthrough", "nailed", "love that", "incredible", "let's go", "woohoo")):
        return "excited", 0.90
    if any(k in t for k in ("great", "glad", "happy", "done", "success", "verified", "welcome", "good morning", "pleasure", "nice")):
        return "happy", 0.82
    if "?" in t or any(k in t for k in ("wonder", "interesting", "curious", "what if", "why ", "how ", "let's see", "investigat")):
        return "curious", 0.80
    if any(k in t for k in ("analyz", "calculat", "compiling", "scanning", "checking", "thinking", "building", "debugging")):
        return "focused", 0.82
    if re.search(r"\b(heh|subtle|ironic|plot twist|fair enough|technically)\b", t):
        return "playful", 0.75
    return "calm", 0.6


class EmotionEngine:
    """Thread-safe mood state with automatic gentle decay back to 'calm'."""

    def __init__(self):
        self._lock = threading.RLock()
        self._emotion = "calm"
        self._intensity = 0.6
        self._reason = ""
        self._expires_at = 0.0

    def set(self, emotion: str, intensity: float = 0.85, reason: str = "", hold_secs: float = 12.0) -> tuple[str, float, str]:
        e = (emotion or "calm").strip().lower()
        if e not in EMOTIONS:
            e = "calm"
        inten = max(0.0, min(1.0, float(intensity)))
        with self._lock:
            self._emotion = e
            self._intensity = inten
            self._reason = (reason or "")[:120]
            self._expires_at = time.monotonic() + max(2.0, float(hold_secs))
            return self._emotion, self._intensity, self._reason

    def current(self) -> tuple[str, float, str]:
        with self._lock:
            if self._emotion != "calm" and time.monotonic() > self._expires_at:
                self._emotion = "calm"
                self._intensity = 0.55
                self._reason = ""
            return self._emotion, self._intensity, self._reason
