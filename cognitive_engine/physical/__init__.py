"""Physical Integration, Robotics Safety & Environmental CV subsystem (Phase C4)."""
from __future__ import annotations

from cognitive_engine.physical.actuators import ActuatorCommandResult, SafetyClampedActuatorBridge
from cognitive_engine.physical.engine import (
    PhysicalEngine,
    get_physical_engine,
    reset_physical_engine_for_tests,
)
from cognitive_engine.physical.models import (
    PhysicalActuatorEvent,
    PhysicalSceneObservation,
    ensure_physical_tables,
)
from cognitive_engine.physical.vision import SpatialAwarenessEngine

__all__ = [
    "ActuatorCommandResult",
    "PhysicalActuatorEvent",
    "PhysicalEngine",
    "PhysicalSceneObservation",
    "SafetyClampedActuatorBridge",
    "SpatialAwarenessEngine",
    "ensure_physical_tables",
    "get_physical_engine",
    "reset_physical_engine_for_tests",
]
