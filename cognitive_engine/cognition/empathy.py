"""Continuous emotional trajectory tracker & adaptive empathy engine for P.A.I."""
from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.emotion import EMOTIONS, infer_emotion_from_text

_STRESS_RE = re.compile(
    r"\b(stressed|overwhelmed|stuck|exhausted|tired|burnt out|annoyed|broken|failing|urgent|deadline|panic|confused|frustrated)\b",
    re.IGNORECASE,
)
_CELEBRATE_RE = re.compile(
    r"\b(nailed it|awesome|brilliant|passed|fixed|works|thank you|thanks|love it|great job|amazing|woohoo)\b",
    re.IGNORECASE,
)
_DEEP_FOCUS_RE = re.compile(
    r"\b(debug|architect|implement|refactor|pipeline|optimize|verify|audit|deploy|calculate|benchmark)\b",
    re.IGNORECASE,
)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pai_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


@dataclass
class EmpathyState:
    valence: float = 0.15       # -1.0 (distressed/frustrated) .. +1.0 (happy/celebratory)
    arousal: float = 0.35       #  0.0 (tired/calm) .. 1.0 (urgent/excited)
    stress_load: float = 0.10   #  0.0 .. 1.0
    warmth: float = 0.70        #  0.0 .. 1.0
    support_style: str = "steady_warmth"
    recommended_emotion: str = "calm"
    recommended_intensity: float = 0.65
    proactive_cooldown_mult: float = 1.0
    last_user_tone: str = "calm"
    turns_observed: int = 0
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EmpathyTracker:
    """Maintains an EMA-smoothed emotional & support posture across sessions."""

    def __init__(self, *, state_path: Path | None = None, alpha: float = 0.35):
        root = _pai_root()
        self.state_path = (state_path or (root / "memory" / "empathy_state.json")).resolve()
        self.alpha = max(0.05, min(0.95, float(alpha)))
        self._lock = threading.RLock()
        self._state = self._load_unlocked()

    def _load_unlocked(self) -> EmpathyState:
        if not self.state_path.is_file():
            return EmpathyState(updated_at=_utcnow_iso())
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                valid_fields = {k: raw[k] for k in EmpathyState.__dataclass_fields__ if k in raw}
                return EmpathyState(**valid_fields)
        except Exception:
            pass
        return EmpathyState(updated_at=_utcnow_iso())

    def _save_unlocked(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def _classify_support_posture(self, st: EmpathyState) -> tuple[str, str, float, float]:
        if st.last_user_tone == "frustrated" and st.stress_load >= 0.55:
            return "gentle_deescalation", "concerned", 0.78, 1.8
        if st.stress_load >= 0.45 or st.valence <= -0.25:
            return "calm_supportive", "concerned", 0.72, 1.6
        if st.valence >= 0.42 and st.arousal >= 0.50:
            return "energized_celebratory", "happy", 0.85, 0.9
        if st.last_user_tone in ("focused", "curious") or st.arousal >= 0.42:
            rec = "curious" if st.last_user_tone == "curious" else "focused"
            return "focused_collaborative", rec, 0.76, 1.35
        return "steady_warmth", "calm", 0.62, 1.0

    def observe_user_text(self, text: str, *, local_hour: int | None = None) -> EmpathyState:
        clean = (text or "").strip()
        if not clean:
            return self.snapshot()

        tone, raw_int = infer_emotion_from_text(clean)
        hr = datetime.now().hour if local_hour is None else int(local_hour)
        late_night = hr >= 23 or hr < 5

        stress_hits = len(_STRESS_RE.findall(clean))
        celebrate_hits = len(_CELEBRATE_RE.findall(clean))
        focus_hits = len(_DEEP_FOCUS_RE.findall(clean))

        target_valence = 0.1
        target_arousal = 0.35
        target_stress = 0.12 if not late_night else 0.25
        target_warmth = 0.72

        if tone in ("frustrated", "concerned") or stress_hits > 0:
            target_valence = -0.65 if (tone == "frustrated" or stress_hits >= 2) else -0.35
            target_arousal = min(0.95, 0.55 + 0.15 * stress_hits)
            target_stress = min(1.0, 0.52 + 0.18 * stress_hits + (0.12 if late_night else 0.0))
            target_warmth = 0.88
        elif tone in ("happy", "excited", "playful") or celebrate_hits > 0:
            target_valence = min(1.0, 0.65 + 0.15 * celebrate_hits)
            target_arousal = 0.70 if tone == "excited" else 0.52
            target_stress = 0.05
            target_warmth = 0.85
        elif tone in ("focused", "curious") or focus_hits > 0:
            target_valence = 0.20
            target_arousal = 0.48
            target_stress = 0.22 if not late_night else 0.30
            target_warmth = 0.68

        a = self.alpha
        with self._lock:
            st = self._state
            st.valence = round((1.0 - a) * st.valence + a * target_valence, 3)
            st.arousal = round((1.0 - a) * st.arousal + a * target_arousal, 3)
            st.stress_load = round((1.0 - a) * st.stress_load + a * target_stress, 3)
            st.warmth = round((1.0 - a) * st.warmth + a * target_warmth, 3)
            if tone != "calm" or focus_hits > 0 or stress_hits > 0:
                st.last_user_tone = (
                    "concerned" if (tone == "calm" and stress_hits > 0)
                    else ("focused" if (tone == "calm" and focus_hits > 0) else tone)
                )
            elif raw_int <= 0.55:
                st.last_user_tone = "calm"
            st.turns_observed += 1
            st.updated_at = _utcnow_iso()

            style, rec_emo, rec_int, mult = self._classify_support_posture(st)
            st.support_style = style
            st.recommended_emotion = rec_emo if rec_emo in EMOTIONS else "calm"
            st.recommended_intensity = round(rec_int, 2)
            st.proactive_cooldown_mult = round(mult, 2)
            self._save_unlocked()
            return EmpathyState(**st.to_dict())

    def snapshot(self) -> EmpathyState:
        with self._lock:
            return EmpathyState(**self._state.to_dict())

    def prompt_guidance(self) -> str:
        st = self.snapshot()
        if st.turns_observed == 0:
            return ""
        style_notes = {
            "gentle_deescalation": "User shows sustained frustration/stress — stay calm, own fixes concisely, avoid defensive tone.",
            "calm_supportive": "User is carrying stress or fatigue — be steady, clear, encouraging, and reduce cognitive load.",
            "focused_collaborative": "User is in deep technical/execution flow — stay crisp, structured, and high-signal.",
            "energized_celebratory": "User has positive momentum — match warmth genuinely without overdoing hype.",
            "steady_warmth": "Maintain balanced, grounded, natural partnership.",
        }
        note = style_notes.get(st.support_style, "Maintain grounded, helpful partnership.")
        return (
            f"Empathy Posture: {st.support_style} | Detected User Tone: {st.last_user_tone} "
            f"(stress={st.stress_load:.2f}, valence={st.valence:+.2f}) -> {note}"
        )
