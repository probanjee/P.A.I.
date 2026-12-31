"""Dedicated secondary FastAPI worker for Lenovo Legion 5i (RTX 3050 8 GB).

Capabilities: Qwen2.5-VL 3B (Ollama), SAM 2.1 small, Stable Fast 3D / TripoSR,
and Blender mesh validation/GLB export. Enforces strict 8 GB local GPU mutex,
HMAC-authenticated registration/heartbeat, asset transfer, cancellation, and
exponential-backoff reconnection when primary node or network drops.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from visual_engine.config import (
    VISUAL_ENGINE_RELEASE,
    ZERO_COST_MODE,
    assert_zero_cost,
    get_or_create_node_secret,
)
from visual_engine.hardware import GpuExecutionManager, HardwareProbe, ResourceProfile
from visual_engine.nodes.auth import sign_node_request
from visual_engine.workers.mesh_tasks import (
    run_mesh_process_task,
    run_reconstruct_3d_task,
    run_rig_inspect_task,
)
from visual_engine.workers.vision_tasks import run_segment_task, run_understand_task

DEFAULT_CAPABILITIES: tuple[str, ...] = ("vlm", "segment", "mesh_3d", "mesh_proc")


class SecondaryWorkerClient:
    """Manages primary registration, periodic heartbeats, job polling & execution."""

    def __init__(
        self,
        *,
        node_id: str = "lenovo-legion-secondary",
        primary_url: str = "http://127.0.0.1:8000",
        worker_url: str | None = None,
        capabilities: tuple[str, ...] = DEFAULT_CAPABILITIES,
        secret: bytes | None = None,
        heartbeat_interval_s: float = 4.0,
        poll_interval_s: float = 1.5,
        work_dir: Path | None = None,
        http_client: httpx.Client | None = None,
        register_default_handlers: bool = True,
    ):
        assert_zero_cost(f"worker:{node_id}", primary_url, zero_cost_mode=ZERO_COST_MODE)
        if worker_url:
            assert_zero_cost(f"worker_ep:{node_id}", worker_url, zero_cost_mode=ZERO_COST_MODE)

        self.node_id = node_id
        self.primary_url = primary_url.rstrip("/")
        self.worker_url = worker_url
        self.capabilities = list(capabilities)
        self.secret = secret if secret is not None else get_or_create_node_secret()
        self.heartbeat_interval_s = heartbeat_interval_s
        self.poll_interval_s = poll_interval_s
        self.work_dir = (work_dir or (Path.cwd() / "worker_cache" / node_id)).resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)

        self.probe = HardwareProbe(node_id=node_id)
        self.gpu_mgr = GpuExecutionManager(self.probe)
        self._client = http_client or httpx.Client(base_url=self.primary_url, timeout=30.0, verify=False)
        self._owns_client = http_client is None
        self._stop = threading.Event()
        self._registered = False
        self._connected = False
        self._cancel_requested_jobs: set[str] = set()
        self._handlers: dict[str, Callable[[dict, Callable[[float, str, str], None], Callable[[], bool], dict], dict]] = {}
        self._threads: list[threading.Thread] = []
        if register_default_handlers:
            self._register_default_handlers()

    def register_handler(self, task_type: str, fn: Callable) -> None:
        self._handlers[task_type] = fn

    def _register_default_handlers(self) -> None:
        def _handle_understand(job_payload: dict, report_progress, is_cancelled, prof_opts: dict) -> dict:
            payload = dict(job_payload.get("input_payload") or {})
            aid = (payload.get("source_asset_id") or payload.get("asset_id") or "").strip()
            if not aid:
                raise ValueError("understand job requires source_asset_id.")
            local_in = self.download_asset(aid, f"{aid}_vlm_in.png")
            try:
                return run_understand_task(
                    local_in,
                    payload,
                    node_id=self.node_id,
                    on_progress=report_progress,
                )
            finally:
                local_in.unlink(missing_ok=True)

        def _handle_segment(job_payload: dict, report_progress, is_cancelled, prof_opts: dict) -> dict:
            payload = dict(job_payload.get("input_payload") or {})
            aid = (payload.get("source_asset_id") or payload.get("asset_id") or "").strip()
            if not aid:
                raise ValueError("segment job requires source_asset_id.")
            local_in = self.download_asset(aid, f"{aid}_sam_in.png")
            out_dir = Path(tempfile.mkdtemp(prefix=f"pai_w_sam_{job_payload['job_id'][:8]}_"))
            prof_name = str(prof_opts.get("profile") or "high")
            try:
                if is_cancelled():
                    raise InterruptedError("Job cancelled before SAM 2.1 execution.")
                seg_res, summary = run_segment_task(
                    local_in,
                    payload,
                    out_dir=out_dir,
                    low_vram=(prof_name in ("low_vram", "cpu_offload")),
                    force_cpu=(prof_name == "cpu_offload"),
                    on_progress=report_progress,
                )
                jid = job_payload["job_id"]
                overlay_asset = None
                if seg_res.overlay_image and seg_res.overlay_image.path.is_file():
                    overlay_asset = self.upload_asset(
                        seg_res.overlay_image.path,
                        kind="image",
                        job_id=jid,
                        label=f"sam2_overlay ({summary['segment_count']})",
                        parent_asset_id=aid,
                        relation_type="segmented_from",
                        metadata=seg_res.overlay_image.metadata,
                        width=seg_res.overlay_image.width,
                        height=seg_res.overlay_image.height,
                    )
                masks_up: list[dict] = []
                cutouts_up: list[dict] = []
                for m_art, c_art in zip(seg_res.masks, seg_res.cutouts):
                    masks_up.append(
                        self.upload_asset(
                            m_art.path,
                            kind="mask",
                            job_id=jid,
                            label=f"segment_mask_{m_art.metadata.get('segment_index', 0)}",
                            parent_asset_id=aid,
                            relation_type="segmented_from",
                            metadata=m_art.metadata,
                            width=m_art.width,
                            height=m_art.height,
                        )
                    )
                    cutouts_up.append(
                        self.upload_asset(
                            c_art.path,
                            kind="image",
                            job_id=jid,
                            label=f"segment_cutout_{c_art.metadata.get('segment_index', 0)}",
                            parent_asset_id=aid,
                            relation_type="segmented_from",
                            metadata=c_art.metadata,
                            width=c_art.width,
                            height=c_art.height,
                        )
                    )
                primary_up = overlay_asset or (cutouts_up[0] if cutouts_up else masks_up[0])
                return {
                    **summary,
                    "node_id": self.node_id,
                    "asset_id": primary_up["id"],
                    "storage_uri": primary_up["storage_uri"],
                    "overlay_asset_id": overlay_asset["id"] if overlay_asset else None,
                    "masks": masks_up,
                    "cutouts": cutouts_up,
                    "profile_used": prof_name,
                }
            finally:
                local_in.unlink(missing_ok=True)
                shutil.rmtree(out_dir, ignore_errors=True)

        def _handle_reconstruct_3d(job_payload: dict, report_progress, is_cancelled, prof_opts: dict) -> dict:
            payload = dict(job_payload.get("input_payload") or {})
            aid = (payload.get("source_asset_id") or payload.get("asset_id") or "").strip()
            if not aid:
                raise ValueError("reconstruct_3d job requires source_asset_id.")
            local_in = self.download_asset(aid, f"{aid}_3d_in.png")
            out_dir = Path(tempfile.mkdtemp(prefix=f"pai_w_3d_{job_payload['job_id'][:8]}_"))
            prof_name = str(prof_opts.get("profile") or "high")
            try:
                if is_cancelled():
                    raise InterruptedError("3D job cancelled before inference.")
                base_sum, exported = run_reconstruct_3d_task(
                    local_in,
                    payload,
                    out_dir=out_dir,
                    low_vram=(prof_name in ("low_vram", "cpu_offload")),
                    force_cpu=(prof_name == "cpu_offload"),
                    on_progress=report_progress,
                )
                jid = job_payload["job_id"]
                uploads: dict[str, dict] = {}
                for fmt, fp in exported.items():
                    if not fp.is_file():
                        continue
                    uploads[fmt] = self.upload_asset(
                        fp,
                        kind="mesh" if fmt == "glb" else "export",
                        job_id=jid,
                        label=f"{base_sum.get('model_id', '3d')} ({fmt.upper()})",
                        parent_asset_id=aid,
                        relation_type="reconstructed_from",
                        metadata={
                            "preview_status": "preview_ready",
                            "format": fmt,
                            "model_id": base_sum.get("model_id"),
                            "has_rigging": False,
                            "has_semantic_decomposition": False,
                            "decomposition_method": base_sum.get("decomposition_method"),
                            "hierarchy": base_sum.get("hierarchy", []),
                            "validation": base_sum.get("validation", {}),
                        },
                    )
                prim = uploads.get("glb") or next(iter(uploads.values()))
                return {
                    **base_sum,
                    "node_id": self.node_id,
                    "asset_id": prim["id"],
                    "storage_uri": prim["storage_uri"],
                    "exports": uploads,
                    "profile_used": prof_name,
                }
            finally:
                local_in.unlink(missing_ok=True)
                shutil.rmtree(out_dir, ignore_errors=True)

        def _handle_mesh_process(job_payload: dict, report_progress, is_cancelled, prof_opts: dict) -> dict:
            payload = dict(job_payload.get("input_payload") or {})
            aid = (payload.get("source_asset_id") or payload.get("asset_id") or "").strip()
            if not aid:
                raise ValueError("mesh_process job requires source_asset_id.")
            local_in = self.download_asset(aid, f"{aid}_in.glb")
            out_dir = Path(tempfile.mkdtemp(prefix=f"pai_w_bl_{job_payload['job_id'][:8]}_"))
            try:
                base_sum, exported = run_mesh_process_task(
                    local_in,
                    payload,
                    out_dir=out_dir,
                    on_progress=report_progress,
                )
                jid = job_payload["job_id"]
                uploads: dict[str, dict] = {}
                for fmt, fp in exported.items():
                    if not fp.is_file():
                        continue
                    uploads[fmt] = self.upload_asset(
                        fp,
                        kind="mesh" if fmt == "glb" else "export",
                        job_id=jid,
                        label=f"blender_{fmt.upper()}",
                        parent_asset_id=aid,
                        relation_type="processed_from",
                        metadata={
                            "preview_status": "preview_ready",
                            "format": fmt,
                            "model_id": "blender-headless",
                            "has_rigging": bool(base_sum.get("has_rigging", False)),
                            "has_semantic_decomposition": False,
                            "decomposition_method": base_sum.get("decomposition_method"),
                            "bones": base_sum.get("bones", []),
                            "hierarchy": base_sum.get("hierarchy", []),
                            "validation": base_sum.get("validation", {}),
                        },
                    )
                prim = uploads.get("glb") or next(iter(uploads.values()))
                return {
                    **base_sum,
                    "node_id": self.node_id,
                    "asset_id": prim["id"],
                    "storage_uri": prim["storage_uri"],
                    "exports": uploads,
                }
            finally:
                local_in.unlink(missing_ok=True)
                shutil.rmtree(out_dir, ignore_errors=True)

        def _handle_rig_inspect(job_payload: dict, report_progress, is_cancelled, prof_opts: dict) -> dict:
            payload = dict(job_payload.get("input_payload") or {})
            aid = (payload.get("source_asset_id") or payload.get("asset_id") or "").strip()
            if not aid:
                raise ValueError("rig_inspect job requires source_asset_id.")
            local_in = self.download_asset(aid, f"{aid}_in.glb")
            try:
                res = run_rig_inspect_task(
                    local_in,
                    payload,
                    on_progress=report_progress,
                )
                return {**res, "node_id": self.node_id}
            finally:
                local_in.unlink(missing_ok=True)

        self._handlers["understand"] = _handle_understand
        self._handlers["segment"] = _handle_segment
        self._handlers["reconstruct_3d"] = _handle_reconstruct_3d
        self._handlers["mesh_process"] = _handle_mesh_process
        self._handlers["rig_inspect"] = _handle_rig_inspect

    def _post_signed(self, path: str, body: dict) -> httpx.Response:
        raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers = sign_node_request(self.node_id, "POST", path, raw, secret=self.secret)
        headers["Content-Type"] = "application/json"
        resp = self._client.post(path, content=raw, headers=headers)
        resp.raise_for_status()
        return resp

    def _get_signed(self, path: str) -> httpx.Response:
        headers = sign_node_request(self.node_id, "GET", path, b"", secret=self.secret)
        resp = self._client.get(path, headers=headers)
        resp.raise_for_status()
        return resp

    def declared_models(self) -> list[dict[str, Any]]:
        """Declare zero-cost local models intended for Lenovo Legion 5i (RTX 3050 8 GB)."""
        return [
            {
                "model_id": "qwen2.5vl:3b",
                "role": "vlm",
                "runtime": "ollama",
                "vram_req_mb": 3400,
                "is_local_zero_cost": True,
                "status": "registered",
            },
            {
                "model_id": "sam2.1_hiera_small",
                "role": "segment",
                "runtime": "pytorch",
                "vram_req_mb": 2200,
                "is_local_zero_cost": True,
                "status": "registered",
            },
            {
                "model_id": "stable-fast-3d",
                "role": "mesh_3d",
                "runtime": "pytorch",
                "vram_req_mb": 5800,
                "is_local_zero_cost": True,
                "status": "registered",
            },
            {
                "model_id": "triposr-fallback",
                "role": "mesh_3d",
                "runtime": "pytorch",
                "vram_req_mb": 4800,
                "is_local_zero_cost": True,
                "status": "registered",
            },
            {
                "model_id": "blender-headless",
                "role": "mesh_proc",
                "runtime": "blender",
                "vram_req_mb": 0,
                "is_local_zero_cost": True,
                "status": "registered",
            },
        ]

    def register_once(self) -> dict:
        snap = self.probe.snapshot()
        payload = {
            "node_id": self.node_id,
            "hostname": snap.hostname,
            "role": "secondary",
            "gpu_name": snap.gpu_name,
            "vram_total_mb": snap.vram_total_mb,
            "vram_free_mb": snap.vram_free_mb,
            "gpu_util_pct": snap.gpu_util_pct,
            "ram_total_mb": snap.ram_total_mb,
            "ram_free_mb": snap.ram_free_mb,
            "cuda_available": snap.cuda_available,
            "capabilities": self.capabilities,
            "models": self.declared_models(),
            "endpoint_url": self.worker_url,
        }
        resp = self._post_signed("/api/nodes/register", payload)
        self._registered = True
        self._connected = True
        return resp.json()

    def heartbeat_once(self) -> dict:
        snap = self.probe.snapshot()
        payload = {
            "node_id": self.node_id,
            "vram_free_mb": snap.vram_free_mb,
            "vram_used_mb": snap.vram_used_mb,
            "gpu_util_pct": snap.gpu_util_pct,
            "ram_free_mb": snap.ram_free_mb,
            "active_job_id": self.gpu_mgr.active_job(),
            "loaded_models": self.gpu_mgr.loaded_models(),
        }
        resp = self._post_signed("/api/nodes/heartbeat", payload)
        data = resp.json()
        for jid in data.get("cancel_jobs") or []:
            self._cancel_requested_jobs.add(jid)
        self._connected = True
        return data

    def download_asset(self, asset_id: str, dest_name: str | None = None) -> Path:
        path = f"/api/assets/{asset_id}/download"
        resp = self._get_signed(path)
        expected_sha = resp.headers.get("X-PAI-Asset-SHA256", "")
        actual_sha = hashlib.sha256(resp.content).hexdigest()
        if expected_sha and actual_sha.lower() != expected_sha.lower():
            raise ValueError("Downloaded asset failed SHA-256 verification.")
        out = self.work_dir / (dest_name or f"{asset_id}.bin")
        out.write_bytes(resp.content)
        return out

    def upload_asset(
        self,
        file_path: Path,
        *,
        kind: str,
        job_id: str = "",
        label: str = "",
        parent_asset_id: str = "",
        relation_type: str = "",
        metadata: dict[str, Any] | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> dict:
        data = file_path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        path = "/api/assets/upload"
        headers = sign_node_request(self.node_id, "POST", path, b"", secret=self.secret)
        form_data: dict[str, str] = {
            "kind": kind,
            "label": label or file_path.name,
            "job_id": job_id,
            "origin_node_id": self.node_id,
            "expected_sha256": sha,
        }
        if parent_asset_id:
            form_data["parent_asset_id"] = parent_asset_id
        if relation_type:
            form_data["relation_type"] = relation_type
        if metadata:
            form_data["metadata_json"] = json.dumps(metadata)
        if width is not None:
            form_data["width"] = str(int(width))
        if height is not None:
            form_data["height"] = str(int(height))

        resp = self._client.post(
            path,
            headers=headers,
            files={"file": (file_path.name, data, "application/octet-stream")},
            data=form_data,
        )
        resp.raise_for_status()
        return resp.json()["asset"]

    def poll_and_execute_once(self) -> bool:
        if not self._registered:
            self.register_once()
        resp = self._get_signed(f"/api/nodes/{self.node_id}/jobs/next")
        job = resp.json().get("job")
        if not job:
            return False

        job_id = job["job_id"]
        task_type = job["task_type"]
        handler = self._handlers.get(task_type)
        if handler is None:
            self._post_signed(
                f"/api/nodes/{self.node_id}/jobs/{job_id}/fail",
                {
                    "error_code": "UNSUPPORTED_TASK",
                    "error_message": f"No handler registered on '{self.node_id}' for '{task_type}'.",
                },
            )
            return True

        def _report_progress(pct: float, stage: str, msg: str = "") -> None:
            self._post_signed(
                f"/api/nodes/{self.node_id}/jobs/{job_id}/progress",
                {"progress_pct": pct, "stage": stage, "message": msg},
            )

        def _is_cancelled() -> bool:
            return job_id in self._cancel_requested_jobs

        try:
            start_prof = ResourceProfile(job.get("resource_profile") or "high")
        except ValueError:
            start_prof = ResourceProfile.HIGH

        try:
            res, metrics = self.gpu_mgr.run_exclusive(
                job_id,
                model_id=f"{task_type}:{self.node_id}",
                fn=lambda prof, opts: handler(
                    job,
                    _report_progress,
                    _is_cancelled,
                    {"profile": prof.value, **opts},
                ),
                start_profile=start_prof,
                unload_after=True,
            )
            if _is_cancelled():
                self._post_signed(
                    f"/api/nodes/{self.node_id}/jobs/{job_id}/fail",
                    {
                        "error_code": "CANCELLED",
                        "error_message": "Job cancelled by user.",
                        "profile_used": metrics.profile.value,
                        "vram_peak_mb": metrics.vram_peak_used_mb,
                        "ram_peak_mb": metrics.ram_used_mb,
                        "duration_ms": metrics.duration_ms,
                    },
                )
            else:
                res_dict = dict(res) if isinstance(res, dict) else {"result": res}
                cuda_peak = max(
                    int(metrics.vram_peak_used_mb),
                    int(res_dict.get("cuda_peak_mb") or 0),
                )
                res_dict.setdefault("duration_ms", int(metrics.duration_ms))
                res_dict["vram_peak_mb"] = cuda_peak
                res_dict.setdefault("vram_after_unload_mb", int(metrics.vram_after_unload_mb))
                self._post_signed(
                    f"/api/nodes/{self.node_id}/jobs/{job_id}/complete",
                    {
                        "result_summary": res_dict,
                        "model_id": res_dict.get("model_id", task_type),
                        "provider_type": "local_secondary_worker",
                        "profile_used": metrics.profile.value,
                        "vram_peak_mb": cuda_peak,
                        "ram_peak_mb": metrics.ram_used_mb,
                        "duration_ms": metrics.duration_ms,
                        "cpu_offload_used": metrics.cpu_offload_used,
                    },
                )
        except Exception as exc:
            err_code = "CANCELLED" if _is_cancelled() else (getattr(exc, "error_code", None) or "EXECUTION_ERROR")
            self._post_signed(
                f"/api/nodes/{self.node_id}/jobs/{job_id}/fail",
                {
                    "error_code": err_code,
                    "error_message": str(exc),
                },
            )
        finally:
            self._cancel_requested_jobs.discard(job_id)
        return True

    def _heartbeat_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                if not self._registered:
                    self.register_once()
                self.heartbeat_once()
                backoff = 1.0
                self._stop.wait(self.heartbeat_interval_s)
            except Exception:
                self._connected = False
                self._registered = False
                self._stop.wait(backoff)
                backoff = min(20.0, backoff * 2.0)

    def _poll_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                worked = self.poll_and_execute_once()
                backoff = 1.0
                if not worked:
                    self._stop.wait(self.poll_interval_s)
            except Exception:
                self._connected = False
                self._stop.wait(backoff)
                backoff = min(20.0, backoff * 2.0)

    def start_background(self) -> None:
        self._stop.clear()
        t_hb = threading.Thread(target=self._heartbeat_loop, daemon=True, name=f"hb-{self.node_id}")
        t_pl = threading.Thread(target=self._poll_loop, daemon=True, name=f"poll-{self.node_id}")
        self._threads = [t_hb, t_pl]
        t_hb.start()
        t_pl.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2.0)
        if self._owns_client:
            self._client.close()


def create_worker_app(client: SecondaryWorkerClient | None = None) -> FastAPI:
    node_id = os.environ.get("PAI_VISUAL_NODE_ID", "lenovo-legion-secondary")
    primary = os.environ.get("PAI_PRIMARY_URL", "http://127.0.0.1:8000")
    worker = client or SecondaryWorkerClient(node_id=node_id, primary_url=primary)

    app = FastAPI(title="P.A.I. Secondary Visual Worker", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health():
        snap = worker.probe.snapshot()
        return JSONResponse(
            {
                "ok": True,
                "release": VISUAL_ENGINE_RELEASE,
                "zero_cost_mode": ZERO_COST_MODE,
                "connected_to_primary": worker._connected,
                "active_job_id": worker.gpu_mgr.active_job(),
                "loaded_models": worker.gpu_mgr.loaded_models(),
                "hardware": snap.to_dict(),
                "capabilities": worker.capabilities,
            }
        )

    return app


app = create_worker_app()
