"""FastAPI router for distributed node coordination, assets, jobs, and WS events."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from visual_engine.config import (
    VISUAL_ENGINE_RELEASE,
    ZERO_COST_MODE,
    ZeroCostViolationError,
    assert_zero_cost,
    get_config,
)
from visual_engine.db.models import VisualModelRegistry, VisualNode
from visual_engine.db.session import db_healthcheck, session_scope
from visual_engine.hardware import HardwareProbe, max_single_node_vram_mb
from visual_engine.nodes.assets import LocalAssetStore
from visual_engine.nodes.auth import secret_fingerprint, verify_node_headers
from visual_engine.permissions import (
    VISUAL_ANALYZE,
    VISUAL_CLOUD_INFER,
    VISUAL_DELETE,
    VISUAL_EDIT,
    VISUAL_EXPORT,
    VISUAL_GENERATE,
    VISUAL_RIG,
    VISUAL_RECONSTRUCT,
    VISUAL_SEGMENT,
    VISUAL_UPLOAD,
    check_visual_permission,
)
from visual_engine.queue.broker import RedisVisualBroker


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


TASK_PERMISSION_MAP: dict[str, str] = {
    "text_to_image": VISUAL_GENERATE,
    "image_to_image": VISUAL_EDIT,
    "inpaint": VISUAL_EDIT,
    "outpaint": VISUAL_EDIT,
    "bg_remove": VISUAL_EDIT,
    "upscale": VISUAL_EDIT,
    "understand": VISUAL_ANALYZE,
    "prompt_enhance": VISUAL_ANALYZE,
    "segment": VISUAL_SEGMENT,
    "reconstruct_3d": VISUAL_RECONSTRUCT,
    "mesh_process": VISUAL_RECONSTRUCT,
    "rig_inspect": VISUAL_RIG,
    "rig": VISUAL_RIG,
    "export": VISUAL_EXPORT,
    "delete": VISUAL_DELETE,
    "cloud_infer": VISUAL_CLOUD_INFER,
}


class ModelCapabilityDecl(BaseModel):
    model_id: str
    role: str
    runtime: str
    vram_req_mb: int = 0
    is_local_zero_cost: bool = True
    endpoint_url: str | None = None
    status: str = "available"
    config: dict[str, Any] = Field(default_factory=dict)


class NodeRegisterBody(BaseModel):
    node_id: str
    hostname: str
    role: str = "secondary"
    gpu_name: str
    vram_total_mb: int
    vram_free_mb: int
    gpu_util_pct: float = 0.0
    ram_total_mb: int
    ram_free_mb: int
    cuda_available: bool = False
    capabilities: list[str] = Field(default_factory=list)
    models: list[ModelCapabilityDecl] = Field(default_factory=list)
    endpoint_url: str | None = None


class NodeHeartbeatBody(BaseModel):
    node_id: str
    vram_free_mb: int
    vram_used_mb: int = 0
    gpu_util_pct: float = 0.0
    ram_free_mb: int
    active_job_id: str | None = None
    loaded_models: list[str] = Field(default_factory=list)


class JobProgressBody(BaseModel):
    progress_pct: float
    stage: str
    message: str = ""


class JobCompleteBody(BaseModel):
    result_summary: dict[str, Any] = Field(default_factory=dict)
    model_id: str = ""
    provider_type: str = "local"
    profile_used: str = "high"
    vram_peak_mb: int = 0
    ram_peak_mb: int = 0
    duration_ms: int = 0
    cpu_offload_used: bool = False


class JobFailBody(BaseModel):
    error_code: str
    error_message: str
    model_id: str = ""
    profile_used: str = "high"
    vram_peak_mb: int = 0
    ram_peak_mb: int = 0
    duration_ms: int = 0
    oom_detected: bool = False
    cpu_offload_used: bool = False


class SubmitJobBody(BaseModel):
    task_type: str
    input_payload: dict[str, Any] = Field(default_factory=dict)
    target_node_id: str | None = None
    resource_profile: str = "high"
    raw_prompt: str | None = None
    negative_prompt: str | None = None
    style_intent: str = "natural"
    provider_id: str | None = None
    endpoint_url: str | None = None
    cloud_authorized: bool = False


class ImageGenerateBody(BaseModel):
    prompt: str
    negative_prompt: str = ""
    style_intent: str = "auto"
    width: int = 1024
    height: int = 1024
    steps: int = 22
    cfg_scale: float = 7.0
    seed: int | None = None
    model_name: str | None = None
    enhance_prompt: bool = True
    resource_profile: str = "high"


class ImageEditBody(BaseModel):
    source_asset_id: str
    prompt: str = ""
    negative_prompt: str = ""
    style_intent: str = "auto"
    denoise: float = 0.65
    steps: int = 22
    cfg_scale: float = 7.0
    seed: int | None = None
    model_name: str | None = None
    append_version: bool = True
    enhance_prompt: bool = True


class ImageInpaintBody(BaseModel):
    source_asset_id: str
    mask_asset_id: str
    prompt: str
    negative_prompt: str = ""
    style_intent: str = "auto"
    denoise: float = 0.85
    steps: int = 24
    cfg_scale: float = 7.0
    grow_mask_by: int = 8
    append_version: bool = True


class ImageOutpaintBody(BaseModel):
    source_asset_id: str
    prompt: str
    negative_prompt: str = ""
    left: int = 128
    top: int = 0
    right: int = 128
    bottom: int = 0
    feathering: int = 40
    denoise: float = 0.92
    steps: int = 24


class ImageSourceOnlyBody(BaseModel):
    source_asset_id: str
    append_version: bool = False


class UnderstandRequestBody(BaseModel):
    source_asset_id: str
    question: str = "Describe this image in detail and identify visible objects."
    enhance_prompt: str | None = None
    target_node_id: str | None = None


class SegmentRequestBody(BaseModel):
    source_asset_id: str
    points: list[list[float]] = Field(default_factory=list)
    boxes: list[list[float]] = Field(default_factory=list)
    auto_everything: bool = False
    max_masks: int = 8
    target_node_id: str | None = None
    resource_profile: str = "high"


class Reconstruct3DBody(BaseModel):
    source_asset_id: str
    foreground_ratio: float = 0.85
    mc_resolution: int = 224
    chunk_size: int = 8192
    export_formats: list[str] = Field(default_factory=lambda: ["glb"])
    separate_islands: bool = True
    fallback_allowed: bool = True
    prefer_triposr: bool = False
    target_node_id: str | None = None
    resource_profile: str = "high"


class MeshProcessBody(BaseModel):
    source_asset_id: str
    operations: list[str] = Field(default_factory=lambda: ["validate", "normalize", "separate_islands"])
    export_formats: list[str] = Field(default_factory=lambda: ["glb", "obj", "stl"])
    target_faces: int | None = None
    explode_factor: float = 0.0
    target_node_id: str | None = None


class MeshExplodeBody(BaseModel):
    source_asset_id: str
    explode_factor: float = 0.75
    export_formats: list[str] = Field(default_factory=lambda: ["glb", "obj", "stl"])
    target_faces: int | None = None
    target_node_id: str | None = None


class RigInspectBody(BaseModel):
    source_asset_id: str
    mode: str = "inspect"  # inspect | validate_rig | anatomical_overlay | auto_rig_static
    anatomical_labels: list[str] = Field(default_factory=list)
    target_node_id: str | None = None


class OrchestrateBody(BaseModel):
    request: str
    source_asset_id: str | None = None
    mask_asset_id: str | None = None
    reference_asset_id: str | None = None
    task_override: str | None = None
    use_ollama: bool = True
    style_intent: str = "auto"
    explode_factor: float = 0.75
    export_formats: list[str] = Field(default_factory=lambda: ["glb", "obj", "stl"])
    target_node_id: str | None = None


def create_visual_router(
    *,
    is_user_authorized: Callable[[Request], bool] | None = None,
    is_ws_token_valid: Callable[[str], bool] | None = None,
    security_manager_fn: Callable[[], Any] | None = None,
    broker: RedisVisualBroker | None = None,
    asset_store: LocalAssetStore | None = None,
) -> APIRouter:
    cfg = get_config()
    active_broker = broker or RedisVisualBroker(
        redis_url=cfg.redis_url,
        database_url=cfg.postgres_url,
        heartbeat_timeout_s=cfg.heartbeat_timeout_s,
    )
    store = asset_store or LocalAssetStore(
        storage_root=cfg.storage_root,
        database_url=cfg.postgres_url,
    )
    probe = HardwareProbe(node_id=cfg.node_id)
    router = APIRouter()
    ws_clients: set[WebSocket] = set()
    event_loop_ref: dict[str, asyncio.AbstractEventLoop | None] = {"loop": None}

    def _broadcast_from_sync(ev: dict) -> None:
        loop = event_loop_ref["loop"]
        if loop is None or loop.is_closed():
            return
        async def _send_all():
            dead: set[WebSocket] = set()
            for ws in list(ws_clients):
                try:
                    await ws.send_json(ev)
                except Exception:
                    dead.add(ws)
            ws_clients.difference_update(dead)
        try:
            asyncio.run_coroutine_threadsafe(_send_all(), loop)
        except Exception:
            pass

    active_broker.add_event_listener(_broadcast_from_sync)

    def _require_user(req: Request) -> None:
        if is_user_authorized is not None and not is_user_authorized(req):
            raise HTTPException(status_code=401, detail="Unauthorized")

    async def _require_node(req: Request, expected_node_id: str | None = None) -> tuple[str, bytes]:
        body = await req.body()
        ok, node_id, reason = verify_node_headers(
            req.headers,
            req.method,
            req.url.path,
            body,
        )
        if not ok:
            raise HTTPException(status_code=401, detail=reason)
        if expected_node_id and node_id != expected_node_id:
            raise HTTPException(status_code=403, detail="Node ID header mismatch.")
        return node_id, body

    async def _require_user_or_node(req: Request) -> bytes:
        body = await req.body()
        if req.headers.get("x-pai-signature"):
            ok, _nid, reason = verify_node_headers(req.headers, req.method, req.url.path, body)
            if not ok:
                raise HTTPException(status_code=401, detail=reason)
            return body
        _require_user(req)
        return body

    @router.get("/api/visual/health")
    async def visual_health(req: Request):
        _require_user(req)
        snap = probe.snapshot()
        with session_scope(active_broker.database_url) as db:
            nodes = db.scalars(select(VisualNode)).all()
            node_rows = [
                {
                    "node_id": n.node_id,
                    "role": n.role,
                    "gpu_name": n.gpu_name,
                    "vram_total_mb": n.vram_total_mb,
                    "vram_free_mb": n.vram_free_mb,
                    "status": n.status,
                    "active_job_id": n.active_job_id,
                }
                for n in nodes
            ]
        return JSONResponse(
            {
                "ok": True,
                "release": VISUAL_ENGINE_RELEASE,
                "zero_cost_mode": ZERO_COST_MODE,
                "postgres_ok": db_healthcheck(active_broker.database_url),
                "redis_ok": active_broker.healthcheck(),
                "primary_hardware": snap.to_dict(),
                "registered_nodes": node_rows,
                "max_single_node_vram_mb": max_single_node_vram_mb(
                    [snap] + node_rows
                ),
                "vram_pooled": False,
            }
        )

    # ── Node Registration, Heartbeat, Discovery, Reconnect & Recovery ────

    @router.post("/api/nodes/register")
    async def register_node(req: Request):
        node_id, body_bytes = await _require_node(req)
        payload = NodeRegisterBody.model_validate_json(body_bytes)
        if payload.node_id != node_id:
            raise HTTPException(status_code=403, detail="Payload node_id must match signed header.")
        if payload.vram_total_mb > 12288 and "pooled" in payload.gpu_name.lower():
            raise HTTPException(status_code=400, detail="Pooled GPU VRAM declarations are rejected.")
        try:
            if payload.endpoint_url:
                assert_zero_cost(f"node:{node_id}", payload.endpoint_url, zero_cost_mode=ZERO_COST_MODE)
            for m in payload.models:
                assert_zero_cost(
                    m.model_id,
                    m.endpoint_url,
                    is_paid=not m.is_local_zero_cost,
                    zero_cost_mode=ZERO_COST_MODE,
                )
        except ZeroCostViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        now = _utcnow()
        fp = secret_fingerprint()
        with session_scope(active_broker.database_url) as db:
            node = db.get(VisualNode, node_id)
            if node is None:
                node = VisualNode(node_id=node_id, hostname=payload.hostname, registered_at=now)
                db.add(node)
            node.hostname = payload.hostname
            node.role = payload.role
            node.gpu_name = payload.gpu_name
            node.vram_total_mb = int(payload.vram_total_mb)
            node.vram_free_mb = int(payload.vram_free_mb)
            node.gpu_util_pct = float(payload.gpu_util_pct)
            node.ram_total_mb = int(payload.ram_total_mb)
            node.ram_free_mb = int(payload.ram_free_mb)
            node.cuda_available = bool(payload.cuda_available)
            node.capabilities_json = {"capabilities": list(payload.capabilities)}
            node.endpoint_url = payload.endpoint_url
            node.auth_fingerprint = fp
            node.status = "online"
            node.last_heartbeat_at = now

            for m in payload.models:
                existing = db.scalar(
                    select(VisualModelRegistry).where(
                        VisualModelRegistry.model_id == m.model_id,
                        VisualModelRegistry.node_id == node_id,
                    )
                )
                if existing is None:
                    existing = VisualModelRegistry(
                        model_id=m.model_id,
                        node_id=node_id,
                        role=m.role,
                        runtime=m.runtime,
                    )
                    db.add(existing)
                existing.role = m.role
                existing.runtime = m.runtime
                existing.vram_req_mb = int(m.vram_req_mb)
                existing.is_local_zero_cost = bool(m.is_local_zero_cost)
                existing.status = m.status
                existing.config_json = dict(m.config)
                existing.updated_at = now

        active_broker.publish_event(
            "visual.node.online",
            {
                "node_id": node_id,
                "role": payload.role,
                "gpu_name": payload.gpu_name,
                "vram_total_mb": payload.vram_total_mb,
                "capabilities": payload.capabilities,
            },
        )
        return JSONResponse({"ok": True, "node_id": node_id, "zero_cost_mode": ZERO_COST_MODE})

    @router.post("/api/nodes/heartbeat")
    async def node_heartbeat(req: Request):
        node_id, body_bytes = await _require_node(req)
        payload = NodeHeartbeatBody.model_validate_json(body_bytes)
        if payload.node_id != node_id:
            raise HTTPException(status_code=403, detail="Payload node_id must match signed header.")
        now = _utcnow()
        reclaimed = active_broker.reclaim_stale_nodes(now=now)
        was_offline = False

        with session_scope(active_broker.database_url) as db:
            node = db.get(VisualNode, node_id)
            if node is None:
                raise HTTPException(status_code=404, detail=f"Node '{node_id}' is not registered.")
            was_offline = node.status != "online"
            node.vram_free_mb = int(payload.vram_free_mb)
            node.gpu_util_pct = float(payload.gpu_util_pct)
            node.ram_free_mb = int(payload.ram_free_mb)
            node.active_job_id = payload.active_job_id
            node.status = "online"
            node.last_heartbeat_at = now

        if was_offline:
            active_broker.publish_event(
                "visual.node.reconnected",
                {"node_id": node_id, "status": "online"},
            )

        cancel_jobs = active_broker.refresh_node_lease(
            node_id, active_job_id=payload.active_job_id
        )
        return JSONResponse(
            {
                "ok": True,
                "cancel_jobs": cancel_jobs,
                "reclaimed": reclaimed,
            }
        )

    @router.get("/api/nodes")
    @router.get("/api/visual/nodes")
    async def list_nodes(req: Request):
        _require_user(req)
        active_broker.reclaim_stale_nodes()
        with session_scope(active_broker.database_url) as db:
            nodes = db.scalars(select(VisualNode).order_by(VisualNode.role, VisualNode.node_id)).all()
            return JSONResponse(
                {
                    "zero_cost_mode": ZERO_COST_MODE,
                    "nodes": [
                        {
                            "node_id": n.node_id,
                            "hostname": n.hostname,
                            "role": n.role,
                            "gpu_name": n.gpu_name,
                            "vram_total_mb": n.vram_total_mb,
                            "vram_free_mb": n.vram_free_mb,
                            "gpu_util_pct": n.gpu_util_pct,
                            "ram_total_mb": n.ram_total_mb,
                            "ram_free_mb": n.ram_free_mb,
                            "cuda_available": n.cuda_available,
                            "capabilities": (n.capabilities_json or {}).get("capabilities", []),
                            "status": n.status,
                            "active_job_id": n.active_job_id,
                            "last_heartbeat_at": n.last_heartbeat_at.isoformat() if n.last_heartbeat_at else None,
                        }
                        for n in nodes
                    ],
                }
            )

    @router.get("/api/nodes/{node_id}/jobs/next")
    async def claim_next_job(node_id: str, req: Request):
        await _require_node(req, expected_node_id=node_id)
        with session_scope(active_broker.database_url) as db:
            node = db.get(VisualNode, node_id)
            if node is None:
                raise HTTPException(status_code=404, detail=f"Node '{node_id}' not registered.")
            caps = list((node.capabilities_json or {}).get("capabilities", []))
        job = active_broker.claim_next_job(node_id, caps)
        return JSONResponse({"job": job})

    @router.post("/api/nodes/{node_id}/jobs/{job_id}/progress")
    async def report_progress(node_id: str, job_id: str, req: Request):
        _, body_bytes = await _require_node(req, expected_node_id=node_id)
        body = JobProgressBody.model_validate_json(body_bytes)
        try:
            job = active_broker.update_progress(
                job_id, node_id, body.progress_pct, body.stage, body.message
            )
            return JSONResponse({"ok": True, "job": job})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/nodes/{node_id}/jobs/{job_id}/complete")
    async def report_complete(node_id: str, job_id: str, req: Request):
        _, body_bytes = await _require_node(req, expected_node_id=node_id)
        body = JobCompleteBody.model_validate_json(body_bytes)
        try:
            job = active_broker.complete_job(
                job_id,
                node_id,
                body.result_summary,
                model_id=body.model_id,
                provider_type=body.provider_type,
                profile_used=body.profile_used,
                vram_peak_mb=body.vram_peak_mb,
                ram_peak_mb=body.ram_peak_mb,
                duration_ms=body.duration_ms,
                cpu_offload_used=body.cpu_offload_used,
            )
            return JSONResponse({"ok": True, "job": job})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/nodes/{node_id}/jobs/{job_id}/fail")
    async def report_fail(node_id: str, job_id: str, req: Request):
        _, body_bytes = await _require_node(req, expected_node_id=node_id)
        body = JobFailBody.model_validate_json(body_bytes)
        try:
            if body.error_code == "CANCELLED":
                job = active_broker.mark_cancelled_ack(job_id, node_id)
            else:
                job = active_broker.fail_job(
                    job_id,
                    node_id,
                    body.error_code,
                    body.error_message,
                    model_id=body.model_id,
                    profile_used=body.profile_used,
                    vram_peak_mb=body.vram_peak_mb,
                    ram_peak_mb=body.ram_peak_mb,
                    duration_ms=body.duration_ms,
                    oom_detected=body.oom_detected,
                    cpu_offload_used=body.cpu_offload_used,
                )
            return JSONResponse({"ok": True, "job": job})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── Jobs & Permissions ────────────────────────────────────────────────

    @router.post("/api/visual/jobs")
    async def submit_job(req: Request):
        _require_user(req)
        body = SubmitJobBody.model_validate(await req.json())
        perm = TASK_PERMISSION_MAP.get(body.task_type, VISUAL_GENERATE)
        sec_mgr = security_manager_fn() if security_manager_fn else None
        decision = check_visual_permission(
            sec_mgr,
            perm,
            zero_cost_mode=ZERO_COST_MODE,
            cloud_authorized=body.cloud_authorized,
        )
        if not decision.allowed:
            raise HTTPException(status_code=403, detail=decision.reason)
        try:
            job = active_broker.enqueue_job(
                task_type=body.task_type,
                input_payload=body.input_payload,
                user_label=getattr(sec_mgr, "user_label", "local") if sec_mgr else "local",
                security_mode=getattr(sec_mgr, "mode", "normal") if sec_mgr else "normal",
                target_node_id=body.target_node_id,
                resource_profile=body.resource_profile,
                raw_prompt=body.raw_prompt,
                negative_prompt=body.negative_prompt,
                style_intent=body.style_intent,
                provider_id=body.provider_id,
                endpoint_url=body.endpoint_url,
            )
            return JSONResponse({"ok": True, "job": job})
        except ZeroCostViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.get("/api/visual/jobs")
    async def list_jobs(req: Request, limit: int = 30):
        _require_user(req)
        return JSONResponse({"jobs": active_broker.list_jobs(limit=max(1, min(100, limit)))})

    @router.get("/api/visual/jobs/{job_id}")
    async def get_job(job_id: str, req: Request):
        _require_user(req)
        try:
            return JSONResponse({"job": active_broker.get_job(job_id)})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/visual/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str, req: Request):
        _require_user(req)
        try:
            return JSONResponse({"ok": True, "job": active_broker.request_cancel(job_id)})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── Secure Asset Transfer (HP Omen <-> Lenovo <-> UI) ─────────────────

    @router.post("/api/assets/upload")
    async def upload_visual_asset(
        req: Request,
        file: UploadFile = File(...),
        kind: str = Form("image"),
        label: str = Form(""),
        job_id: str = Form(""),
        origin_node_id: str = Form("hp-omen-primary"),
        expected_sha256: str = Form(""),
        parent_asset_id: str = Form(""),
        relation_type: str = Form(""),
        metadata_json: str = Form(""),
        width: int | None = Form(None),
        height: int | None = Form(None),
    ):
        is_node = bool(req.headers.get("x-pai-signature"))
        if is_node:
            # Multipart requests sign path+timestamp+node_id; body hash is validated via expected_sha256
            ok, nid, reason = verify_node_headers(req.headers, req.method, req.url.path, b"")
            if not ok:
                # Try strict check when header omits body hash or wait: verify_node_headers compares
                # actual_body_hash only if x-pai-body-sha256 was set, so sign_node_request(..., b"") matches!
                raise HTTPException(status_code=401, detail=reason)
            origin_node_id = nid
        else:
            _require_user(req)
            sec_mgr = security_manager_fn() if security_manager_fn else None
            dec = check_visual_permission(sec_mgr, VISUAL_UPLOAD, zero_cost_mode=ZERO_COST_MODE)
            if not dec.allowed:
                raise HTTPException(status_code=403, detail=dec.reason)

        parsed_meta: dict[str, Any] = {}
        if metadata_json.strip():
            try:
                loaded = json.loads(metadata_json)
                if isinstance(loaded, dict):
                    parsed_meta = loaded
            except Exception:
                pass

        data = await file.read()
        try:
            asset = store.save_bytes(
                data,
                kind=kind,
                filename=file.filename or "asset.bin",
                label=label,
                mime_type=file.content_type,
                width=width,
                height=height,
                origin_node_id=origin_node_id,
                job_id=job_id or None,
                metadata=parsed_meta,
                parent_asset_id=parent_asset_id or None,
                relation_type=relation_type or None,
                expected_sha256=expected_sha256 or None,
            )
            return JSONResponse({"ok": True, "asset": asset})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/assets/{asset_id}")
    async def get_visual_asset_meta(asset_id: str, req: Request):
        await _require_user_or_node(req)
        try:
            return JSONResponse({"asset": store.get_asset(asset_id)})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/assets/{asset_id}/download")
    async def download_visual_asset(asset_id: str, req: Request, token: str = ""):
        if req.headers.get("x-pai-signature"):
            ok, _nid, reason = verify_node_headers(req.headers, req.method, req.url.path, b"")
            if not ok:
                raise HTTPException(status_code=401, detail=reason)
        elif token:
            if is_ws_token_valid is not None and not is_ws_token_valid(token.strip()):
                raise HTTPException(status_code=401, detail="Unauthorized")
        else:
            _require_user(req)

        try:
            path, mime, sha = store.resolve_download_path(asset_id)
            return FileResponse(
                str(path),
                media_type=mime,
                filename=path.name,
                headers={"X-PAI-Asset-SHA256": sha},
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _enqueue_visual_task(
        req: Request,
        *,
        task_type: str,
        perm: str,
        payload: dict[str, Any],
        target_node_id: str | None,
        provider_id: str,
        endpoint_url: str | None,
        raw_prompt: str | None = None,
        negative_prompt: str | None = None,
        style_intent: str = "auto",
        resource_profile: str = "high",
    ) -> JSONResponse:
        _require_user(req)
        sec_mgr = security_manager_fn() if security_manager_fn else None
        decision = check_visual_permission(sec_mgr, perm, zero_cost_mode=ZERO_COST_MODE)
        if not decision.allowed:
            raise HTTPException(status_code=403, detail=decision.reason)
        job = active_broker.enqueue_job(
            task_type=task_type,
            input_payload=payload,
            user_label=getattr(sec_mgr, "user_label", "local") if sec_mgr else "local",
            security_mode=getattr(sec_mgr, "mode", "normal") if sec_mgr else "normal",
            target_node_id=target_node_id,
            resource_profile=resource_profile,
            raw_prompt=raw_prompt,
            negative_prompt=negative_prompt,
            style_intent=style_intent,
            provider_id=provider_id,
            endpoint_url=endpoint_url,
        )
        return JSONResponse({"ok": True, "job": job})

    def _enqueue_image_task(
        req: Request,
        *,
        task_type: str,
        perm: str,
        payload: dict[str, Any],
        raw_prompt: str | None = None,
        negative_prompt: str | None = None,
        style_intent: str = "auto",
        resource_profile: str = "high",
    ) -> JSONResponse:
        return _enqueue_visual_task(
            req,
            task_type=task_type,
            perm=perm,
            payload=payload,
            target_node_id=cfg.node_id,
            provider_id="comfyui_local",
            endpoint_url=cfg.comfyui_url,
            raw_prompt=raw_prompt,
            negative_prompt=negative_prompt,
            style_intent=style_intent,
            resource_profile=resource_profile,
        )

    @router.post("/api/visual/images/generate")
    async def generate_image_ep(req: Request):
        body = ImageGenerateBody.model_validate(await req.json())
        return _enqueue_image_task(
            req,
            task_type="text_to_image",
            perm=VISUAL_GENERATE,
            payload=body.model_dump(),
            raw_prompt=body.prompt,
            negative_prompt=body.negative_prompt,
            style_intent=body.style_intent,
            resource_profile=body.resource_profile,
        )

    @router.post("/api/visual/images/edit")
    async def edit_image_ep(req: Request):
        body = ImageEditBody.model_validate(await req.json())
        return _enqueue_image_task(
            req,
            task_type="image_to_image",
            perm=VISUAL_EDIT,
            payload=body.model_dump(),
            raw_prompt=body.prompt,
            negative_prompt=body.negative_prompt,
            style_intent=body.style_intent,
        )

    @router.post("/api/visual/images/inpaint")
    async def inpaint_image_ep(req: Request):
        body = ImageInpaintBody.model_validate(await req.json())
        return _enqueue_image_task(
            req,
            task_type="inpaint",
            perm=VISUAL_EDIT,
            payload={
                **body.model_dump(),
                "extra": {"grow_mask_by": body.grow_mask_by},
            },
            raw_prompt=body.prompt,
            negative_prompt=body.negative_prompt,
            style_intent=body.style_intent,
        )

    @router.post("/api/visual/images/outpaint")
    async def outpaint_image_ep(req: Request):
        body = ImageOutpaintBody.model_validate(await req.json())
        return _enqueue_image_task(
            req,
            task_type="outpaint",
            perm=VISUAL_EDIT,
            payload={
                **body.model_dump(),
                "extra": {
                    "pad": {
                        "left": body.left,
                        "top": body.top,
                        "right": body.right,
                        "bottom": body.bottom,
                        "feathering": body.feathering,
                    }
                },
            },
            raw_prompt=body.prompt,
            negative_prompt=body.negative_prompt,
        )

    @router.post("/api/visual/images/remove-bg")
    async def remove_bg_ep(req: Request):
        body = ImageSourceOnlyBody.model_validate(await req.json())
        return _enqueue_image_task(
            req,
            task_type="bg_remove",
            perm=VISUAL_EDIT,
            payload=body.model_dump(),
            raw_prompt="background removal",
        )

    @router.post("/api/visual/images/upscale")
    async def upscale_image_ep(req: Request):
        body = ImageSourceOnlyBody.model_validate(await req.json())
        return _enqueue_image_task(
            req,
            task_type="upscale",
            perm=VISUAL_EDIT,
            payload=body.model_dump(),
            raw_prompt="upscale 4x",
        )

    @router.post("/api/visual/understand")
    async def understand_image_ep(req: Request):
        body = UnderstandRequestBody.model_validate(await req.json())
        return _enqueue_visual_task(
            req,
            task_type="understand",
            perm=VISUAL_ANALYZE,
            payload=body.model_dump(),
            target_node_id=body.target_node_id,
            provider_id="qwen2.5vl_local",
            endpoint_url=cfg.ollama_url,
            raw_prompt=body.question,
            style_intent="natural",
            resource_profile="balanced",
        )

    @router.post("/api/visual/segment")
    async def segment_image_ep(req: Request):
        body = SegmentRequestBody.model_validate(await req.json())
        return _enqueue_visual_task(
            req,
            task_type="segment",
            perm=VISUAL_SEGMENT,
            payload=body.model_dump(),
            target_node_id=body.target_node_id,
            provider_id="sam2_local",
            endpoint_url=None,
            raw_prompt="sam2.1_hiera_small segmentation",
            style_intent="natural",
            resource_profile=body.resource_profile,
        )

    @router.post("/api/visual/3d/reconstruct")
    async def reconstruct_3d_ep(req: Request):
        body = Reconstruct3DBody.model_validate(await req.json())
        return _enqueue_visual_task(
            req,
            task_type="reconstruct_3d",
            perm=VISUAL_RECONSTRUCT,
            payload=body.model_dump(),
            target_node_id=body.target_node_id,
            provider_id="local_3d_recon",
            endpoint_url=None,
            raw_prompt="image-to-3d reconstruction",
            style_intent="natural",
            resource_profile=body.resource_profile,
        )

    @router.post("/api/visual/3d/process")
    async def process_mesh_ep(req: Request):
        body = MeshProcessBody.model_validate(await req.json())
        return _enqueue_visual_task(
            req,
            task_type="mesh_process",
            perm=VISUAL_RECONSTRUCT,
            payload=body.model_dump(),
            target_node_id=body.target_node_id,
            provider_id="blender_headless",
            endpoint_url=None,
            raw_prompt="blender mesh validation and processing",
            style_intent="natural",
            resource_profile="balanced",
        )

    @router.post("/api/visual/3d/export")
    async def export_mesh_ep(req: Request):
        body = MeshProcessBody.model_validate(await req.json())
        return _enqueue_visual_task(
            req,
            task_type="mesh_process",
            perm=VISUAL_EXPORT,
            payload=body.model_dump(),
            target_node_id=body.target_node_id,
            provider_id="blender_headless",
            endpoint_url=None,
            raw_prompt="blender mesh export",
            style_intent="natural",
            resource_profile="balanced",
        )

    @router.get("/api/visual/3d/hierarchy/{asset_id}")
    async def get_mesh_hierarchy(asset_id: str, req: Request):
        _require_user(req)
        try:
            info = store.get_asset(asset_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        meta = info.get("metadata") or {}
        hist = store.get_asset_history(asset_id)
        return JSONResponse(
            {
                "asset_id": asset_id,
                "label": info.get("label"),
                "format": meta.get("format", "glb"),
                "model_id": meta.get("model_id"),
                "has_rigging": bool(meta.get("has_rigging", False)),
                "has_semantic_decomposition": bool(meta.get("has_semantic_decomposition", False)),
                "decomposition_method": meta.get("decomposition_method", "geometric_connected_islands_only"),
                "bones": meta.get("bones", []),
                "hierarchy": meta.get("hierarchy", []),
                "validation": meta.get("validation", {}),
                "relations": hist,
            }
        )

    @router.post("/api/visual/3d/explode")
    async def explode_mesh_ep(req: Request):
        body = MeshExplodeBody.model_validate(await req.json())
        payload = body.model_dump()
        payload["operations"] = ["validate", "normalize", "separate_islands", "explode_islands"]
        return _enqueue_visual_task(
            req,
            task_type="mesh_process",
            perm=VISUAL_RECONSTRUCT,
            payload=payload,
            target_node_id=body.target_node_id,
            provider_id="blender_headless",
            endpoint_url=None,
            raw_prompt=f"blender exploded view (factor={body.explode_factor})",
            style_intent="natural",
            resource_profile="balanced",
        )

    @router.post("/api/visual/3d/rig-inspect")
    async def rig_inspect_ep(req: Request):
        body = RigInspectBody.model_validate(await req.json())
        return _enqueue_visual_task(
            req,
            task_type="rig_inspect",
            perm=VISUAL_RIG,
            payload=body.model_dump(),
            target_node_id=body.target_node_id,
            provider_id="blender_rigging_inspector",
            endpoint_url=None,
            raw_prompt=f"blender rigify inspect ({body.mode})",
            style_intent="natural",
            resource_profile="balanced",
        )

    @router.post("/api/visual/orchestrate")
    async def orchestrate_visual_ep(req: Request):
        from visual_engine.orchestrator import VisualIntelligenceOrchestrator

        _require_user(req)
        body = OrchestrateBody.model_validate(await req.json())
        sec_mgr = security_manager_fn() if security_manager_fn else None
        orch = VisualIntelligenceOrchestrator(broker=active_broker, node_id=cfg.node_id)
        try:
            res = orch.submit(
                body.request,
                security_manager=sec_mgr,
                source_asset_id=body.source_asset_id,
                mask_asset_id=body.mask_asset_id,
                reference_asset_id=body.reference_asset_id,
                task_override=body.task_override,
                use_ollama=body.use_ollama,
                style_intent=body.style_intent,
                explode_factor=body.explode_factor,
                export_formats=body.export_formats,
                target_node_id=body.target_node_id,
            )
            return JSONResponse(res)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── Interactive Three.js Visual Workspace (Offline Zero-CDN) ──────────

    _ws_static_dir = (cfg.pai_root / "dashboard" / "static" / "visual_workspace").resolve()

    @router.get("/visual")
    async def visual_workspace_index():
        idx = _ws_static_dir / "index.html"
        if not idx.is_file():
            raise HTTPException(status_code=404, detail="Visual Workspace UI not found.")
        return FileResponse(str(idx), media_type="text/html")

    @router.get("/visual-static/{file_path:path}")
    async def visual_workspace_static(file_path: str):
        target = (_ws_static_dir / file_path).resolve()
        if not target.is_relative_to(_ws_static_dir) or not target.is_file():
            raise HTTPException(status_code=404, detail="Static file not found.")
        ext = target.suffix.lower()
        media_map = {
            ".js": "application/javascript",
            ".mjs": "application/javascript",
            ".css": "text/css",
            ".html": "text/html",
            ".json": "application/json",
            ".svg": "image/svg+xml",
            ".png": "image/png",
        }
        return FileResponse(str(target), media_type=media_map.get(ext))

    @router.get("/api/visual/assets")
    async def list_visual_assets(req: Request, kind: str | None = None, limit: int = 30):
        _require_user(req)
        return JSONResponse({"assets": store.list_assets(kind=kind, limit=limit)})

    @router.get("/api/visual/assets/{asset_id}/history")
    async def get_visual_asset_history(asset_id: str, req: Request):
        _require_user(req)
        try:
            return JSONResponse({"history": store.get_asset_history(asset_id)})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/visual/assets/{asset_id}/promote")
    async def promote_visual_asset(asset_id: str, req: Request):
        _require_user(req)
        try:
            return JSONResponse({"ok": True, "asset": store.promote_asset(asset_id)})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/api/visual/assets/{asset_id}")
    async def delete_visual_asset(asset_id: str, req: Request, confirm: bool = False):
        _require_user(req)
        sec_mgr = security_manager_fn() if security_manager_fn else None
        dec = check_visual_permission(sec_mgr, VISUAL_DELETE, zero_cost_mode=ZERO_COST_MODE)
        if not dec.allowed:
            raise HTTPException(status_code=403, detail=dec.reason)
        if dec.requires_confirmation and not confirm:
            raise HTTPException(
                status_code=409,
                detail="Explicit confirmation required for asset deletion (?confirm=true).",
            )
        try:
            return JSONResponse({"ok": True, **store.delete_asset(asset_id, purge_files=True)})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── Namespaced Visual WebSocket ───────────────────────────────────────

    @router.websocket("/ws/visual")
    async def visual_ws(websocket: WebSocket, token: str = ""):
        tok = token.strip()
        if is_ws_token_valid is not None and not is_ws_token_valid(tok):
            await websocket.close(code=4001)
            return
        event_loop_ref["loop"] = asyncio.get_running_loop()
        await websocket.accept()
        ws_clients.add(websocket)
        await websocket.send_json(
            {
                "event": "visual.ws.connected",
                "zero_cost_mode": ZERO_COST_MODE,
                "jobs": active_broker.list_jobs(limit=10),
            }
        )
        try:
            while True:
                msg = await websocket.receive_json()
                if msg.get("action") == "ping":
                    await websocket.send_json({"event": "visual.ws.pong"})
        except WebSocketDisconnect:
            pass
        finally:
            ws_clients.discard(websocket)

    return router
