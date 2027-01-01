"""Advanced Analysis & Tactical Logic subsystem (Phase C3)."""
from __future__ import annotations

from cognitive_engine.tactical.anomaly import AnomalyReport, TelemetryAnomalyDetector
from cognitive_engine.tactical.engine import (
    TacticalEngine,
    get_tactical_engine,
    reset_tactical_engine_for_tests,
)
from cognitive_engine.tactical.models import (
    TacticalBriefing,
    TacticalTelemetrySample,
    ensure_tactical_tables,
)
from cognitive_engine.tactical.predictor import RoutinePredictor

__all__ = [
    "AnomalyReport",
    "RoutinePredictor",
    "TacticalBriefing",
    "TacticalEngine",
    "TacticalTelemetrySample",
    "TelemetryAnomalyDetector",
    "ensure_tactical_tables",
    "get_tactical_engine",
    "reset_tactical_engine_for_tests",
]
