"""FastAPI endpoints for inspecting local IoT devices & telemetry (read-only / Creator-gated)."""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request

from cognitive_engine.iot.hub import get_iot_hub

_CREATOR_MODES = frozenset({"creator", "unconfigured"})


def create_iot_router(
    *,
    is_user_authorized: Callable[[Request], bool],
    security_manager_fn: Callable[[], Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/cognitive/iot", tags=["cognitive-iot"])

    def _check_access(request: Request) -> str:
        if not is_user_authorized(request):
            raise HTTPException(status_code=401, detail="Unauthorized")
        sm = security_manager_fn() if security_manager_fn else None
        mode = getattr(sm, "mode", "creator") if sm is not None else "creator"
        if mode not in _CREATOR_MODES:
            raise HTTPException(
                status_code=403,
                detail=f"IoT Hub routes require Creator biometric authentication (current mode={mode}).",
            )
        return mode

    @router.get("/status")
    def iot_status(request: Request) -> dict[str, Any]:
        _check_access(request)
        return get_iot_hub().status()

    @router.get("/devices")
    def iot_devices(request: Request, room: str = "", device_type: str = "") -> dict[str, Any]:
        _check_access(request)
        devs = get_iot_hub().list_devices(
            room=room or None,
            device_type=device_type or None,
        )
        return {"devices": devs, "count": len(devs)}

    @router.post("/devices/{device_id}/telemetry")
    def iot_device_telemetry(device_id: str, request: Request) -> dict[str, Any]:
        mode = _check_access(request)
        res = get_iot_hub().query_telemetry(device_id, security_mode=mode)
        return {
            "ok": res.ok,
            "status": res.status,
            "detail": res.detail,
            "observed_state": res.observed_state,
        }

    return router
