"""Unified Physical Integration & Environmental CV facade (Phase C4)."""
from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any

from cognitive_engine.physical.actuators import ActuatorCommandResult, SafetyClampedActuatorBridge
from cognitive_engine.physical.models import (
    PhysicalActuatorEvent,
    PhysicalSceneObservation,
    ensure_physical_tables,
)
from cognitive_engine.physical.vision import SpatialAwarenessEngine


class PhysicalEngine:
    """Coordinates camera/scene CV analysis, safety-clamped robotics, E-stop & Postgres audit."""

    def __init__(
        self,
        *,
        actuators_path: Path | None = None,
        database_url: str | None = None,
        sync_postgres: bool = True,
        sync_cognition: bool | None = None,
        ollama_url: str | None = None,
    ):
        self.database_url = database_url
        self.sync_postgres = bool(sync_postgres)
        self.sync_cognition = (actuators_path is None) if sync_cognition is None else bool(sync_cognition)
        self._pg_ready: bool | None = None
        self.vision = SpatialAwarenessEngine(ollama_url=ollama_url)
        self.actuators = SafetyClampedActuatorBridge(actuators_path=actuators_path)

    def _ensure_pg(self) -> bool:
        if not self.sync_postgres:
            return False
        if self._pg_ready is None:
            self._pg_ready = ensure_physical_tables(self.database_url)
        return bool(self._pg_ready)

    def _log_event(
        self,
        *,
        actuator_id: str,
        command: str,
        params: dict[str, Any],
        outcome: str,
        security_mode: str,
        detail: str,
    ) -> str:
        ev_id = str(uuid.uuid4())
        if self._ensure_pg():
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope

                url = self.database_url or get_config().postgres_url
                with session_scope(url) as db:
                    db.add(
                        PhysicalActuatorEvent(
                            id=ev_id,
                            actuator_id=actuator_id,
                            command=command,
                            params_json=dict(params or {}),
                            outcome=outcome,
                            security_mode=security_mode,
                            detail=detail[:1000],
                        )
                    )
            except Exception:
                pass
        return ev_id

    def analyze_scene(
        self,
        image_path: Path,
        *,
        source: str = "camera",
        prev_image_path: Path | None = None,
        use_vlm: bool = False,
        use_sam2: bool = False,
        question: str = "Identify visible objects, workspace hazards, and spatial layout.",
        output_dir: Path | None = None,
        security_mode: str = "creator",
    ) -> dict[str, Any]:
        obs = self.vision.inspect_frame(
            image_path,
            source=source,
            prev_image_path=prev_image_path,
            use_vlm=use_vlm,
            use_sam2=use_sam2,
            question=question,
            output_dir=output_dir,
        )
        if self._ensure_pg():
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope

                url = self.database_url or get_config().postgres_url
                with session_scope(url) as db:
                    db.add(
                        PhysicalSceneObservation(
                            id=obs["id"],
                            source=obs["source"],
                            image_path=obs["image_path"][:512],
                            width=obs["width"],
                            height=obs["height"],
                            mean_luma=obs["mean_luma"],
                            edge_density=obs["edge_density"],
                            motion_score=obs["motion_score"],
                            region_count=obs["region_count"],
                            objects_json=list(obs.get("objects") or []),
                            summary=obs["summary"][:2000],
                        )
                    )
            except Exception:
                pass

        if self.sync_cognition:
            try:
                from cognitive_engine.cognition.cognition_service import get_cognition_service
                get_cognition_service().record_turn(
                    "assistant",
                    f"[PhysicalCV] {obs['summary'][:300]}",
                    security_mode=security_mode,
                    session_id="physical_cv",
                )
            except Exception:
                pass
        return obs

    def emergency_stop(self, *, reason: str = "user_emergency_stop", security_mode: str = "creator") -> dict[str, Any]:
        res = self.actuators.trigger_estop(reason=reason)
        self._log_event(
            actuator_id="__all__",
            command="emergency_stop",
            params={"reason": reason},
            outcome="estop_triggered",
            security_mode=security_mode,
            detail=f"Latched E-stop; notified={res['notified']}, unreachable={res['unreachable']}",
        )
        return res

    def clear_estop(self, *, security_mode: str = "creator") -> dict[str, Any]:
        res = self.actuators.clear_estop()
        self._log_event(
            actuator_id="__all__",
            command="clear_estop",
            params={},
            outcome="executed",
            security_mode=security_mode,
            detail="Creator confirmed E-stop release.",
        )
        return res

    def execute_motion(
        self,
        actuator_id: str,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        security_mode: str = "creator",
    ) -> tuple[ActuatorCommandResult, str]:
        res = self.actuators.command_motion(actuator_id, command, params)
        ev_id = self._log_event(
            actuator_id=actuator_id,
            command=command,
            params=dict(params or {}),
            outcome=res.status.lower(),
            security_mode=security_mode,
            detail=res.detail,
        )
        if self.sync_cognition and res.ok:
            try:
                from cognitive_engine.cognition.cognition_service import get_cognition_service
                get_cognition_service().record_turn(
                    "assistant",
                    f"[PhysicalActuator] Executed '{command}' on '{actuator_id}': {res.status}",
                    security_mode=security_mode,
                    session_id="physical_actuators",
                )
            except Exception:
                pass
        return res, ev_id

    def status(self) -> dict[str, Any]:
        return {
            **self.actuators.status(),
            "postgres_enabled": self._ensure_pg(),
        }


_PHYS_LOCK = threading.Lock()
_PHYS_SINGLETON: PhysicalEngine | None = None


def get_physical_engine() -> PhysicalEngine:
    global _PHYS_SINGLETON
    with _PHYS_LOCK:
        if _PHYS_SINGLETON is None:
            _PHYS_SINGLETON = PhysicalEngine()
        return _PHYS_SINGLETON


def reset_physical_engine_for_tests() -> None:
    global _PHYS_SINGLETON
    with _PHYS_LOCK:
        _PHYS_SINGLETON = None
