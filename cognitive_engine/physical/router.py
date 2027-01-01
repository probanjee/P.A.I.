"""FastAPI endpoints for physical system status & immediate emergency stop."""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request

from cognitive_engine.physical.engine import get_physical_engine

_CREATOR_MODES = frozenset({"creator", "unconfigured"})


def create_physical_router(
    *,
    is_user_authorized: Callable[[Request], bool],
    security_manager_fn: Callable[[], Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/cognitive/physical", tags=["cognitive-physical"])

    def _mode() -> str:
        sm = security_manager_fn() if security_manager_fn else None
        return getattr(sm, "mode", "creator") if sm is not None else "creator"

    @router.get("/status")
    def physical_status(request: Request) -> dict[str, Any]:
        if not is_user_authorized(request):
            raise HTTPException(status_code=401, detail="Unauthorized")
        return get_physical_engine().status()

    @router.get("/actuators")
    def physical_actuators(request: Request) -> dict[str, Any]:
        if not is_user_authorized(request):
            raise HTTPException(status_code=401, detail="Unauthorized")
        mode = _mode()
        if mode not in _CREATOR_MODES:
            raise HTTPException(
                status_code=403,
                detail=f"Actuator inventory requires Creator verification (mode={mode}).",
            )
        acts = get_physical_engine().actuators.list_actuators()
        return {"actuators": acts, "count": len(acts)}

    @router.post("/estop")
    def physical_estop(request: Request, reason: str = "dashboard_emergency_stop") -> dict[str, Any]:
        if not is_user_authorized(request):
            raise HTTPException(status_code=401, detail="Unauthorized")
        return get_physical_engine().emergency_stop(reason=reason, security_mode=_mode())

    return router
