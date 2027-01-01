"""Deterministic time-of-day + Markov transition routine predictor with biometric privacy."""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_CREATOR_VISIBLE_MODES = frozenset({"creator", "creator_pending_voice", "unconfigured"})
_MAX_EVENTS = 600
_MIN_OBSERVATIONS = 3


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _pai_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _normalize_label(raw: str) -> str:
    clean = re.sub(r"\s+", " ", (raw or "").strip())
    return clean[:80]


class RoutinePredictor:
    """Learns observed time-bin and transition workflows without fabricating predictions."""

    def __init__(self, *, routines_path: Path | None = None, min_observations: int = _MIN_OBSERVATIONS):
        root = _pai_root()
        self.routines_path = (routines_path or (root / "memory" / "tactical_routines.json")).resolve()
        self.min_observations = max(2, int(min_observations))
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[dict[str, Any]]:
        if not self.routines_path.is_file():
            return []
        try:
            raw = json.loads(self.routines_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return raw[-_MAX_EVENTS:]
        except Exception:
            pass
        return []

    def _save_unlocked(self, items: list[dict[str, Any]]) -> None:
        self.routines_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.routines_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items[-_MAX_EVENTS:], indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.routines_path)

    def reset_history(self) -> None:
        with self._lock:
            self._save_unlocked([])

    def observe_event(
        self,
        action_label: str,
        *,
        hour: int | None = None,
        weekday: int | None = None,
        source: str = "interaction",
        security_mode: str = "creator",
    ) -> dict[str, Any] | None:
        label = _normalize_label(action_label)
        if not label or security_mode == "locked":
            return None
        now = datetime.now()
        h = int(now.hour if hour is None else hour) % 24
        wd = int(now.weekday() if weekday is None else weekday) % 7
        entry = {
            "ts": _utcnow().isoformat(),
            "label": label,
            "hour": h,
            "weekday": wd,
            "is_weekend": wd >= 5,
            "source": (source or "interaction")[:32],
            "security_mode": security_mode,
        }
        with self._lock:
            items = self._load_unlocked()
            items.append(entry)
            self._save_unlocked(items)
        return entry

    def predict_next(
        self,
        *,
        hour: int | None = None,
        weekday: int | None = None,
        last_label: str | None = None,
        security_mode: str = "creator",
        top_k: int = 3,
    ) -> dict[str, Any]:
        """Predict highest-support workflows filtered by biometric privacy tier."""
        if security_mode == "locked":
            return {
                "status": "LOCKED",
                "total_samples": 0,
                "predictions": [],
                "message": "Routine forecasts are locked until 3D face verification succeeds.",
            }

        can_see_private = security_mode in _CREATOR_VISIBLE_MODES
        with self._lock:
            all_items = self._load_unlocked()

        visible = [
            it for it in all_items
            if can_see_private or it.get("security_mode") == security_mode
        ]
        if len(visible) < self.min_observations:
            return {
                "status": "INSUFFICIENT_HISTORY",
                "total_samples": len(visible),
                "min_required": self.min_observations,
                "predictions": [],
                "message": (
                    f"Only {len(visible)}/{self.min_observations} visible routine events recorded; "
                    "not enough history to forecast habits reliably."
                ),
            }

        now = datetime.now()
        target_h = int(now.hour if hour is None else hour) % 24
        target_wd = int(now.weekday() if weekday is None else weekday) % 7
        target_weekend = target_wd >= 5
        last_clean = _normalize_label(last_label or "").lower()

        scores: dict[str, float] = {}
        supports: dict[str, int] = {}

        for idx, it in enumerate(visible):
            lbl = it["label"]
            ih = int(it.get("hour", 0)) % 24
            dh = min(abs(target_h - ih), 24 - abs(target_h - ih))
            # Time proximity weight: exact hour=1.0, +-1h=0.6, +-2h=0.25, else 0.05 baseline
            if dh == 0:
                tw = 1.0
            elif dh == 1:
                tw = 0.6
            elif dh == 2:
                tw = 0.25
            else:
                tw = 0.05

            if bool(it.get("is_weekend")) == target_weekend:
                tw *= 1.25

            # Markov transition bonus when preceding event matches last_label
            if last_clean and idx > 0 and visible[idx - 1]["label"].lower() == last_clean:
                tw += 0.9

            scores[lbl] = scores.get(lbl, 0.0) + tw
            supports[lbl] = supports.get(lbl, 0) + 1

        total_w = sum(scores.values()) or 1.0
        ranked = sorted(scores.items(), key=lambda kv: (kv[1], supports.get(kv[0], 0)), reverse=True)
        preds = []
        for lbl, w in ranked[: max(1, int(top_k))]:
            cnt = supports[lbl]
            # Confidence scales gently with sample count saturation (never overclaims on tiny n)
            maturity = min(1.0, len(visible) / 10.0)
            conf = round((w / total_w) * maturity, 3)
            preds.append({
                "label": lbl,
                "confidence": conf,
                "evidence_count": cnt,
                "hour_window": f"{target_h:02d}:00",
            })

        return {
            "status": "READY",
            "total_samples": len(visible),
            "predictions": preds,
            "message": f"Computed {len(preds)} prediction(s) from {len(visible)} observed routine events.",
        }
