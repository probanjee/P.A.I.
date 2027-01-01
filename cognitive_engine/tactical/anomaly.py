"""CPU-local scikit-learn + statistical anomaly & drift detector for telemetry vectors."""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import IsolationForest

from cognitive_engine.tactical.models import TacticalTelemetrySample, ensure_tactical_tables

_MAX_SAMPLES = 240
_DEFAULT_MIN_BASELINE = 8


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow_iso() -> str:
    return _utcnow().isoformat()


def _pai_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


@dataclass
class AnomalyReport:
    status: str  # INSUFFICIENT_BASELINE | NOMINAL | ELEVATED_DRIFT | ANOMALY
    is_anomaly: bool
    isolation_score: float | None
    sample_count: int
    min_required: int
    drivers: list[str] = field(default_factory=list)
    slopes: dict[str, float] = field(default_factory=dict)
    latest: dict[str, Any] = field(default_factory=dict)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_vector(sample: dict[str, Any]) -> list[float]:
    temp = sample.get("cpu_temp_c")
    temp_val = float(temp) if (temp is not None and float(temp) > 0) else 45.0
    return [
        float(sample.get("cpu_percent") or 0.0),
        float(sample.get("ram_percent") or 0.0),
        float(sample.get("gpu_percent") or 0.0),
        float(sample.get("vram_used_mb") or 0.0),
        temp_val,
        float(sample.get("iot_offline_count") or 0),
    ]


class TelemetryAnomalyDetector:
    """Rolling IsolationForest + z-score/linear-slope detector running strictly on CPU."""

    _FEATURE_NAMES = ("cpu_percent", "ram_percent", "gpu_percent", "vram_used_mb", "cpu_temp_c", "iot_offline_count")

    def __init__(
        self,
        *,
        telemetry_path: Path | None = None,
        database_url: str | None = None,
        sync_postgres: bool = True,
        min_baseline_samples: int = _DEFAULT_MIN_BASELINE,
    ):
        root = _pai_root()
        self.telemetry_path = (telemetry_path or (root / "memory" / "tactical_telemetry.json")).resolve()
        self.database_url = database_url
        self.sync_postgres = bool(sync_postgres)
        self.min_baseline_samples = max(4, int(min_baseline_samples))
        self._lock = threading.RLock()
        self._pg_ready: bool | None = None

    def _ensure_pg(self) -> bool:
        if not self.sync_postgres:
            return False
        if self._pg_ready is None:
            self._pg_ready = ensure_tactical_tables(self.database_url)
        return bool(self._pg_ready)

    def _load_unlocked(self) -> list[dict[str, Any]]:
        if not self.telemetry_path.is_file():
            return []
        try:
            raw = json.loads(self.telemetry_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return raw[-_MAX_SAMPLES:]
        except Exception:
            pass
        return []

    def _save_unlocked(self, items: list[dict[str, Any]]) -> None:
        self.telemetry_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.telemetry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items[-_MAX_SAMPLES:], indent=2), encoding="utf-8")
        tmp.replace(self.telemetry_path)

    def reset_baseline(self) -> None:
        with self._lock:
            self._save_unlocked([])

    def sample_count(self) -> int:
        with self._lock:
            return len(self._load_unlocked())

    def record_and_evaluate(
        self,
        sample: dict[str, Any],
        *,
        source: str = "host",
        persist_pg: bool = True,
    ) -> tuple[dict[str, Any], AnomalyReport]:
        """Append a telemetry observation, score against prior baseline, and return report."""
        entry = {
            "id": str(uuid.uuid4()),
            "ts": _utcnow_iso(),
            "source": str(source or "host")[:48],
            "cpu_percent": round(float(sample.get("cpu_percent") or 0.0), 2),
            "ram_percent": round(float(sample.get("ram_percent") or 0.0), 2),
            "gpu_percent": round(float(sample.get("gpu_percent") or 0.0), 2),
            "vram_used_mb": round(float(sample.get("vram_used_mb") or 0.0), 1),
            "cpu_temp_c": (
                round(float(sample["cpu_temp_c"]), 2)
                if sample.get("cpu_temp_c") is not None and float(sample["cpu_temp_c"]) > 0
                else None
            ),
            "iot_offline_count": int(sample.get("iot_offline_count") or 0),
        }

        with self._lock:
            items = self._load_unlocked()
            report = self._score_vector_unlocked(items, entry)
            items.append(entry)
            self._save_unlocked(items)
            report.sample_count = len(items)

        if persist_pg and self._ensure_pg():
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope

                url = self.database_url or get_config().postgres_url
                with session_scope(url) as db:
                    db.add(
                        TacticalTelemetrySample(
                            id=entry["id"],
                            source=entry["source"],
                            cpu_percent=entry["cpu_percent"],
                            ram_percent=entry["ram_percent"],
                            gpu_percent=entry["gpu_percent"],
                            vram_used_mb=entry["vram_used_mb"],
                            cpu_temp_c=entry["cpu_temp_c"],
                            iot_offline_count=entry["iot_offline_count"],
                            anomaly_score=float(report.isolation_score or 0.0),
                            is_anomaly=bool(report.is_anomaly),
                        )
                    )
            except Exception:
                pass
        return entry, report

    def assess_latest(self) -> AnomalyReport:
        with self._lock:
            items = self._load_unlocked()
            if not items:
                return AnomalyReport(
                    status="INSUFFICIENT_BASELINE",
                    is_anomaly=False,
                    isolation_score=None,
                    sample_count=0,
                    min_required=self.min_baseline_samples,
                    summary=f"No telemetry samples recorded yet (need {self.min_baseline_samples} baseline samples).",
                )
            history, latest = items[:-1], items[-1]
            rep = self._score_vector_unlocked(history, latest)
            rep.sample_count = len(items)
            return rep

    def _score_vector_unlocked(
        self,
        history: list[dict[str, Any]],
        probe: dict[str, Any],
    ) -> AnomalyReport:
        if len(history) < self.min_baseline_samples:
            return AnomalyReport(
                status="INSUFFICIENT_BASELINE",
                is_anomaly=False,
                isolation_score=None,
                sample_count=len(history),
                min_required=self.min_baseline_samples,
                latest=dict(probe),
                summary=(
                    f"Collecting baseline telemetry ({len(history)}/{self.min_baseline_samples} "
                    "samples); ML anomaly scoring inactive until baseline completes."
                ),
            )

        X_hist = np.asarray([_to_vector(it) for it in history], dtype=float)
        x_now = np.asarray([_to_vector(probe)], dtype=float)

        # Guard constant columns before IsolationForest / z-score math
        means = X_hist.mean(axis=0)
        stds = np.where(X_hist.std(axis=0) > 1e-6, X_hist.std(axis=0), 1.0)
        X_scaled = (X_hist - means) / stds
        x_now_scaled = (x_now - means) / stds

        # Fit scikit-learn IsolationForest strictly on CPU baseline vectors
        iso = IsolationForest(
            n_estimators=64,
            contamination=0.08,
            random_state=42,
        )
        iso.fit(X_scaled)
        pred = int(iso.predict(x_now_scaled)[0])  # -1 anomaly, +1 nominal
        raw_score = float(iso.decision_function(x_now_scaled)[0])  # negative -> outlier

        drivers: list[str] = []
        for idx, name in enumerate(self._FEATURE_NAMES):
            col_std = float(X_hist[:, idx].std())
            val = float(x_now[0, idx])
            base_mean = float(means[idx])
            if col_std > 1e-6:
                z = (val - base_mean) / col_std
                if z >= 2.5:
                    drivers.append(f"{name}={val:.1f} (+{z:.1f} std vs mean {base_mean:.1f})")
            elif abs(val - base_mean) > 5.0 and val > base_mean:
                drivers.append(f"{name}={val:.1f} (baseline steady at {base_mean:.1f})")

        # Linear drift slope over last <= 12 points including probe
        recent_tail = history[-11:] + [probe]
        slopes: dict[str, float] = {}
        drift_flags: list[str] = []
        if len(recent_tail) >= 5:
            x_idx = np.arange(len(recent_tail), dtype=float)
            x_centered = x_idx - x_idx.mean()
            denom = float(np.dot(x_centered, x_centered)) or 1.0
            for idx, name in ((1, "ram_percent"), (3, "vram_used_mb"), (4, "cpu_temp_c")):
                ys = np.asarray([_to_vector(r)[idx] for r in recent_tail], dtype=float)
                slope = float(np.dot(x_centered, ys - ys.mean()) / denom)
                slopes[name] = round(slope, 2)
                if name == "ram_percent" and slope >= 2.0:
                    drift_flags.append(f"RAM rising +{slope:.1f}%/sample")
                elif name == "vram_used_mb" and slope >= 250.0:
                    drift_flags.append(f"VRAM climbing +{slope:.0f} MB/sample")
                elif name == "cpu_temp_c" and slope >= 1.5:
                    drift_flags.append(f"Thermal drift +{slope:.1f}°C/sample")

        is_iso_outlier = (pred == -1 and (raw_score < -0.02 or len(drivers) > 0)) or any(
            "+3." in d or "+4." in d or "+5." in d or "+6." in d or "+7." in d or "+8." in d or "+9." in d
            for d in drivers
        )
        if is_iso_outlier:
            status = "ANOMALY"
        elif drift_flags or drivers:
            status = "ELEVATED_DRIFT"
        else:
            status = "NOMINAL"

        combined_drivers = drivers + drift_flags
        if status == "ANOMALY":
            summary = (
                f"IsolationForest detected telemetry anomaly (score={raw_score:.3f}, "
                f"n={len(history)}): {'; '.join(combined_drivers) or 'multivariate shift'}."
            )
        elif status == "ELEVATED_DRIFT":
            summary = (
                f"Elevated resource trend (IsolationForest score={raw_score:.3f}): "
                f"{'; '.join(combined_drivers)}."
            )
        else:
            summary = f"System telemetry nominal (IsolationForest score={raw_score:.3f}, baseline_n={len(history)})."

        return AnomalyReport(
            status=status,
            is_anomaly=(status == "ANOMALY"),
            isolation_score=round(raw_score, 4),
            sample_count=len(history) + 1,
            min_required=self.min_baseline_samples,
            drivers=combined_drivers,
            slopes=slopes,
            latest=dict(probe),
            summary=summary,
        )
