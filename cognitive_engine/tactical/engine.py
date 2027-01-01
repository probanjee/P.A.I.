"""Unified Tactical Engine synthesizing CPU ML anomaly analysis, routines, cognition & IoT."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cognitive_engine.tactical.anomaly import AnomalyReport, TelemetryAnomalyDetector
from cognitive_engine.tactical.models import TacticalBriefing, ensure_tactical_tables
from cognitive_engine.tactical.predictor import RoutinePredictor

_CREATOR_VISIBLE_MODES = frozenset({"creator", "creator_pending_voice", "unconfigured"})


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _sample_live_telemetry(iot_hub=None) -> dict[str, Any]:
    sample: dict[str, Any] = {
        "cpu_percent": 0.0,
        "ram_percent": 0.0,
        "gpu_percent": 0.0,
        "vram_used_mb": 0.0,
        "cpu_temp_c": None,
        "iot_offline_count": 0,
    }
    try:
        from actions.system_monitor import get_system_status

        st = get_system_status()
        sample["cpu_percent"] = float(st.get("cpu_percent") or 0.0)
        sample["ram_percent"] = float(st.get("ram_percent") or 0.0)
        sample["gpu_percent"] = float(st.get("gpu_percent") or 0.0)
        sample["cpu_temp_c"] = st.get("cpu_temp_c")
    except Exception:
        pass

    try:
        from visual_engine.hardware import HardwareProbe

        snap = HardwareProbe().snapshot()
        gpus = snap.get("gpus") or []
        if gpus:
            sample["vram_used_mb"] = float(gpus[0].get("used_vram_mb") or 0.0)
            if sample["gpu_percent"] <= 0.0:
                sample["gpu_percent"] = float(gpus[0].get("utilization_pct") or 0.0)
    except Exception:
        pass

    if iot_hub is not None:
        try:
            devs = iot_hub.list_devices()
            sample["iot_offline_count"] = sum(1 for d in devs if not d.get("online"))
        except Exception:
            pass
    return sample


class TacticalEngine:
    """Combines CPU ML telemetry anomaly scoring, routine forecasting & active briefings."""

    def __init__(
        self,
        *,
        telemetry_path: Path | None = None,
        routines_path: Path | None = None,
        database_url: str | None = None,
        sync_postgres: bool = True,
        min_baseline_samples: int = 8,
        min_routine_obs: int = 3,
        cognition_service=None,
        iot_hub=None,
    ):
        self.database_url = database_url
        self.sync_postgres = bool(sync_postgres)
        self._cognition_service = cognition_service
        self._iot_hub = iot_hub
        self.isolated_mode = telemetry_path is not None or routines_path is not None
        self.anomaly = TelemetryAnomalyDetector(
            telemetry_path=telemetry_path,
            database_url=database_url,
            sync_postgres=sync_postgres,
            min_baseline_samples=min_baseline_samples,
        )
        self.predictor = RoutinePredictor(
            routines_path=routines_path,
            min_observations=min_routine_obs,
        )

    def _get_cognition(self):
        if self._cognition_service is not None:
            return self._cognition_service
        if self.isolated_mode:
            return None
        try:
            from cognitive_engine.cognition.cognition_service import get_cognition_service
            return get_cognition_service()
        except Exception:
            return None

    def _get_iot(self):
        if self._iot_hub is not None:
            return self._iot_hub
        if self.isolated_mode:
            return None
        try:
            from cognitive_engine.iot.hub import get_iot_hub
            return get_iot_hub()
        except Exception:
            return None

    def record_telemetry(
        self,
        sample: dict[str, Any] | None = None,
        *,
        source: str = "host",
        persist_pg: bool = True,
    ) -> tuple[dict[str, Any], AnomalyReport]:
        vec = sample if sample is not None else _sample_live_telemetry(self._get_iot())
        return self.anomaly.record_and_evaluate(vec, source=source, persist_pg=persist_pg)

    def generate_briefing(
        self,
        *,
        security_mode: str = "creator",
        hour: int | None = None,
        weekday: int | None = None,
        last_label: str | None = None,
        persist_pg: bool = False,
    ) -> dict[str, Any]:
        """Synthesize prioritized tactical intelligence honoring biometric privacy."""
        anom = self.anomaly.assess_latest()
        can_see_private = security_mode in _CREATOR_VISIBLE_MODES
        recommendations: list[dict[str, str]] = []

        if anom.status == "ANOMALY":
            recommendations.append({
                "priority": "HIGH",
                "category": "telemetry_anomaly",
                "detail": anom.summary,
            })
        elif anom.status == "ELEVATED_DRIFT":
            recommendations.append({
                "priority": "MEDIUM",
                "category": "telemetry_drift",
                "detail": anom.summary,
            })

        forecast = self.predictor.predict_next(
            hour=hour,
            weekday=weekday,
            last_label=last_label,
            security_mode=security_mode,
            top_k=3,
        )
        if can_see_private and forecast.get("predictions"):
            top = forecast["predictions"][0]
            recommendations.append({
                "priority": "TACTICAL",
                "category": "routine_forecast",
                "detail": (
                    f"Likely upcoming focus around {top['hour_window']}: '{top['label']}' "
                    f"(confidence={top['confidence']:.2f}, n={top['evidence_count']})."
                ),
            })

        if can_see_private:
            cog = self._get_cognition()
            if cog is not None:
                try:
                    ws = cog.episodic.get_working_state(security_mode=security_mode)
                    goals = ws.get("active_goals") or []
                    if goals:
                        recommendations.append({
                            "priority": "GOAL",
                            "category": "ongoing_goals",
                            "detail": f"Active Creator goal(s): {'; '.join(goals[:3])}",
                        })
                except Exception:
                    pass

            iot = self._get_iot()
            if iot is not None:
                try:
                    st = iot.status()
                    if st.get("device_count", 0) > 0:
                        offline = st["device_count"] - st["online_count"]
                        recommendations.append({
                            "priority": "LOW" if offline == 0 else "MEDIUM",
                            "category": "iot_hub",
                            "detail": (
                                f"IoT Hub: {st['online_count']}/{st['device_count']} registered local device(s) online."
                            ),
                        })
                except Exception:
                    pass

        overall_status = (
            "alert" if anom.status == "ANOMALY"
            else ("watch" if anom.status == "ELEVATED_DRIFT" else "nominal")
        )
        if anom.status == "INSUFFICIENT_BASELINE" and not recommendations:
            overall_status = "insufficient_baseline"

        summary_lines = [r["detail"] for r in recommendations] or [anom.summary]
        briefing = {
            "id": str(uuid.uuid4()),
            "status": overall_status,
            "security_mode": security_mode,
            "anomaly": anom.to_dict(),
            "forecast": forecast,
            "recommendations": recommendations,
            "summary": " | ".join(summary_lines),
            "generated_at": _utcnow().isoformat(),
        }

        if persist_pg and self.sync_postgres and ensure_tactical_tables(self.database_url):
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope

                url = self.database_url or get_config().postgres_url
                with session_scope(url) as db:
                    db.add(
                        TacticalBriefing(
                            id=briefing["id"],
                            security_mode=security_mode,
                            status=overall_status,
                            summary=briefing["summary"][:2000],
                            recommendations_json=recommendations,
                        )
                    )
            except Exception:
                pass
        return briefing

    def build_prompt_context(self, *, security_mode: str = "creator") -> str:
        """Compact tactical block injected into system prompt / autonomous reflection."""
        if security_mode == "locked":
            return ""
        br = self.generate_briefing(security_mode=security_mode, persist_pg=False)
        recs = br.get("recommendations") or []
        if not recs and br["anomaly"]["status"] == "INSUFFICIENT_BASELINE":
            return ""
        lines = [f"[TACTICAL INTELLIGENCE BRIEFING | status={br['status']}]"]
        if recs:
            for r in recs[:4]:
                lines.append(f"- [{r['priority']}] {r['detail'][:220]}")
        else:
            lines.append(f"- {br['anomaly']['summary']}")
        return "\n".join(lines) + "\n\n"


_ENGINE_LOCK = threading.Lock()
_ENGINE_SINGLETON: TacticalEngine | None = None


def get_tactical_engine() -> TacticalEngine:
    global _ENGINE_SINGLETON
    with _ENGINE_LOCK:
        if _ENGINE_SINGLETON is None:
            _ENGINE_SINGLETON = TacticalEngine()
        return _ENGINE_SINGLETON


def reset_tactical_engine_for_tests() -> None:
    global _ENGINE_SINGLETON
    with _ENGINE_LOCK:
        _ENGINE_SINGLETON = None
