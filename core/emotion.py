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
    "frustrated",
)

# (brow_offset, lid_offset, lip_wide_offset, sway_mult, smile_curve, head_roll)
_EXPRESSION_MAP: dict[str, tuple[float, float, float, float, float, float]] = {
    "calm":       (0.00,  0.00,  0.00, 1.00,  0.00,  0.000),
    "happy":      (0.32,  0.04,  0.52, 1.18,  0.52,  0.025),
    "curious":    (0.46,  0.12,  0.06, 1.12,  0.12,  0.068),
    "focused":    (-0.28, -0.06, -0.08, 0.86, -0.04, -0.015),
    "concerned":  (-0.36, -0.04, -0.26, 0.80, -0.44, -0.042),
    "excited":    (0.54,  0.16,  0.42, 1.36,  0.48,  0.032),
    "playful":    (0.28,  0.02,  0.40, 1.24,  0.44, -0.052),
    "frustrated": (-0.62, -0.22, -0.18, 0.72, -0.68, -0.055),
}

# Reactor Orb kinetic + optical accent shifts per emotion
# (spin_mult, energy_boost, flow_boost, accent_rgb, tint_mix)
_ORB_EMO_MAP: dict[str, tuple[float, float, float, tuple[int, int, int], float]] = {
    "calm":       (1.00, 0.00, 0.00, (0, 212, 255),   0.00),
    "happy":      (1.18, 0.16, 0.18, (255, 222, 104), 0.34),
    "curious":    (1.22, 0.14, 0.22, (92, 255, 232),  0.40),
    "focused":    (0.88, 0.10, 0.06, (222, 246, 255), 0.28),
    "concerned":  (0.68, -0.08, -0.05, (255, 112, 68), 0.56),
    "excited":    (1.48, 0.28, 0.36, (255, 236, 132), 0.44),
    "playful":    (1.30, 0.18, 0.26, (255, 146, 212), 0.42),
    "frustrated": (1.26, 0.22, 0.12, (255, 42, 68),   0.72),
}


def face_params(emotion: str, intensity: float = 0.85) -> tuple[float, float, float, float, float, float]:
    """Return (brow_offset, lid_offset, lip_wide_offset, sway_mult, smile_curve, head_roll)."""
    e = (emotion or "calm").strip().lower()
    b, l, w, s, sm, rl = _EXPRESSION_MAP.get(e, _EXPRESSION_MAP["calm"])
    k = max(0.0, min(1.0, float(intensity)))
    return b * k, l * k, w * k, 1.0 + (s - 1.0) * k, sm * k, rl * k


def orb_emotion_params(emotion: str, intensity: float = 0.85) -> tuple[float, float, float, tuple[int, int, int], float]:
    """Return (spin_mult, energy_boost, flow_boost, tint_rgb, tint_mix)."""
    e = (emotion or "calm").strip().lower()
    sp, en, fl, rgb, mix = _ORB_EMO_MAP.get(e, _ORB_EMO_MAP["calm"])
    k = max(0.0, min(1.0, float(intensity)))
    return 1.0 + (sp - 1.0) * k, en * k, fl * k, rgb, mix * k


def infer_emotion_from_text(text: str) -> tuple[str, float]:
    """Detect genuine emotional tone from speech without over-triggering on routine '?'."""
    t = (text or "").strip().lower()
    if not t:
        return "calm", 0.5

    if any(k in t for k in (
        "cannot tolerate", "disrespect", "shutting down the whole system",
        "check yourself", "cut that cheap", "not jarvis", "knockoff",
    )):
        return "frustrated", 0.98
    if any(k in t for k in (
        "error", "failed", "warning", "blocked", "careful", "sorry",
        "unfortunately", "crash", "risk", "problem", "worried", "tired",
        "stressed", "hurt", "sad", "bad news", "trouble", "broke",
    )):
        return "concerned", 0.86
    if any(k in t for k in (
        "cannot tolerate", "disrespect", "shutting down the whole system",
        "check yourself", "cut that cheap", "not jarvis", "knockoff",
    )):
        return "frustrated", 0.98
    if any(k in t for k in (
        "awesome", "brilliant", "breakthrough", "nailed", "love that",
        "incredible", "let's go", "woohoo", "amazing", "fantastic", "wow",
    )):
        return "excited", 0.90
    if any(k in t for k in (
        "cannot tolerate", "disrespect", "shutting down the whole system",
        "check yourself", "cut that cheap", "not jarvis", "knockoff",
    )):
        return "frustrated", 0.98
    if any(k in t for k in (
        "great", "glad", "happy", "wonderful", "success", "verified",
        "welcome", "good morning", "good evening", "pleasure", "lovely",
        "thank you", "thanks", "enjoy",
    )):
        return "happy", 0.82
    if any(k in t for k in (
        "cannot tolerate", "disrespect", "shutting down the whole system",
        "check yourself", "cut that cheap", "not jarvis", "knockoff",
    )):
        return "frustrated", 0.98
    if any(k in t for k in (
        "wonder", "fascinating", "interesting", "curious", "what if",
        "intriguing", "let's explore", "investigat", "imagine if",
    )):
        return "curious", 0.82
    if any(k in t for k in (
        "cannot tolerate", "disrespect", "shutting down the whole system",
        "check yourself", "cut that cheap", "not jarvis", "knockoff",
    )):
        return "frustrated", 0.98
    if any(k in t for k in (
        "analyz", "calculat", "compiling", "scanning", "debugging",
        "diagnos", "building", "inspecting", "working on",
    )):
        return "focused", 0.80
    if re.search(r"\b(heh|haha|funny|plot twist|fair enough|teasing|kidding|joking)\b", t):
        return "playful", 0.80
    return "calm", 0.55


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

    def smooth_shift(
        self,
        emotion: str,
        intensity: float = 0.75,
        reason: str = "",
        hold_secs: float = 18.0,
    ) -> tuple[str, float, str]:
        """Smooth intensity transitions when sustained emotional tone is present."""
        with self._lock:
            cur_e, cur_i, _ = self.current()
            target_e = (emotion or "calm").strip().lower()
            if target_e not in EMOTIONS:
                target_e = "calm"
            blended_i = round(0.45 * cur_i + 0.55 * max(0.0, min(1.0, float(intensity))), 2)
            # Only switch active label away from non-calm if intensity >= 0.58 or same emotion
            chosen_e = target_e if (cur_e == "calm" or target_e == cur_e or float(intensity) >= 0.58) else cur_e
            return self.set(chosen_e, blended_i, reason=reason, hold_secs=hold_secs)
