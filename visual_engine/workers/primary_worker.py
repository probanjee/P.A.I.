"""HP Omen (RTX 5050 8 GB) primary image generation worker & asset history manager."""
from __future__ import annotations

import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import func, select

from visual_engine.config import ZERO_COST_MODE, get_config
from visual_engine.db.models import (
    VisualAsset,
    VisualAssetRelation,
    VisualAssetVersion,
    VisualModelRegistry,
    VisualNode,
    VisualPrompt,
)
from visual_engine.db.session import session_scope
from visual_engine.hardware import GpuExecutionManager, HardwareProbe, ResourceProfile
from visual_engine.nodes.assets import LocalAssetStore, sha256_bytes
from visual_engine.prompts import optimize_prompt_local
from visual_engine.providers.base import ImageGenRequest
from visual_engine.providers.comfyui import ComfyUIImageProvider
from visual_engine.queue.broker import RedisVisualBroker


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PrimaryImageWorker:
    """Runs local ComfyUI image tasks exclusively on HP Omen's 8 GB RTX 5050."""

    def __init__(
        self,
        *,
        node_id: str | None = None,
        broker: RedisVisualBroker | None = None,
        asset_store: LocalAssetStore | None = None,
        provider: ComfyUIImageProvider | None = None,
    ):
        cfg = get_config()
        self.cfg = cfg
        self.node_id = node_id or cfg.node_id
        self.probe = HardwareProbe(self.node_id)
        self.gpu_mgr = GpuExecutionManager(self.probe)
        self.provider = provider or ComfyUIImageProvider(
            base_url=cfg.comfyui_url,
            comfyui_dir=cfg.comfyui_dir,
        )
        self.gpu_mgr.register_unload_hook("comfyui_local", self.provider.unload_models)

        self.broker = broker or RedisVisualBroker(
            redis_url=cfg.redis_url,
            database_url=cfg.postgres_url,
            heartbeat_timeout_s=cfg.heartbeat_timeout_s,
        )
        self.store = asset_store or LocalAssetStore(
            storage_root=cfg.storage_root,
            database_url=cfg.postgres_url,
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._comfy_proc: subprocess.Popen | None = None

    def ensure_comfyui_running(self, timeout_s: float = 60.0) -> bool:
        """Start local ComfyUI on 127.0.0.1:8188 if not already reachable."""
        if self.provider.health().get("ok"):
            return True

        comfy_py = self.cfg.comfyui_dir / ".venv" / "Scripts" / "python.exe"
        main_py = self.cfg.comfyui_dir / "main.py"
        if not comfy_py.is_file() or not main_py.is_file():
            return False

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [
            str(comfy_py),
            str(main_py),
            "--listen",
            "127.0.0.1",
            "--port",
            "8188",
            "--normalvram",
        ]
        self._comfy_proc = subprocess.Popen(
            cmd,
            cwd=str(self.cfg.comfyui_dir),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.provider.health().get("ok"):
                return True
            if self._comfy_proc.poll() is not None:
                return False
            time.sleep(1.0)
        return False

    def register_primary_node(self) -> None:
        snap = self.probe.snapshot()
        health = self.provider.health()
        ckpts = health.get("checkpoints") or []
        now = _utcnow()
        with session_scope(self.broker.database_url) as db:
            node = db.get(VisualNode, self.node_id)
            if node is None:
                node = VisualNode(node_id=self.node_id, hostname=snap.hostname, registered_at=now)
                db.add(node)
            node.hostname = snap.hostname
            node.role = "primary"
            node.gpu_name = snap.gpu_name
            node.vram_total_mb = snap.vram_total_mb
            node.vram_free_mb = snap.vram_free_mb
            node.gpu_util_pct = snap.gpu_util_pct
            node.ram_total_mb = snap.ram_total_mb
            node.ram_free_mb = snap.ram_free_mb
            node.cuda_available = snap.cuda_available
            node.capabilities_json = {"capabilities": ["image_gen"]}
            node.endpoint_url = self.provider.base_url
            node.status = "online"
            node.last_heartbeat_at = now

            for ck in ckpts:
                reg = db.scalar(
                    select(VisualModelRegistry).where(
                        VisualModelRegistry.model_id == ck,
                        VisualModelRegistry.node_id == self.node_id,
                    )
                )
                if reg is None:
                    reg = VisualModelRegistry(
                        model_id=ck,
                        node_id=self.node_id,
                        role="image_gen",
                        runtime="comfyui",
                    )
                    db.add(reg)
                reg.vram_req_mb = 5800 if "xl" in ck.lower() else 3500
                reg.is_local_zero_cost = True
                reg.status = "available"
                reg.updated_at = now

    def _resolve_source_path(self, payload: dict, key: str = "source_asset_id") -> Path | None:
        aid = (payload.get(key) or "").strip()
        if aid:
            p, _mime, _sha = self.store.resolve_download_path(aid)
            return p
        raw_path = (payload.get(key.replace("_asset_id", "_path")) or "").strip()
        if raw_path:
            p = Path(raw_path).expanduser().resolve()
            if p.is_file():
                return p
        return None

    def _save_result_versioned(
        self,
        *,
        file_bytes: bytes,
        filename: str,
        label: str,
        mime_type: str,
        width: int | None,
        height: int | None,
        job_id: str,
        metadata: dict,
        parent_asset_id: str | None = None,
        relation_type: str = "derived_from",
        in_place_refinement: bool = False,
    ) -> dict:
        if in_place_refinement and parent_asset_id:
            # Append a new version onto the parent asset while preserving history
            digest = sha256_bytes(file_bytes)
            dest = self.store._safe_dest("image", parent_asset_id, f"v_{uuid.uuid4().hex[:6]}_{filename}")
            dest.write_bytes(file_bytes)
            now = _utcnow()
            with session_scope(self.broker.database_url) as db:
                asset = db.get(VisualAsset, parent_asset_id)
                if asset is None or asset.is_deleted:
                    raise KeyError(f"Parent asset '{parent_asset_id}' not found.")
                max_v = db.scalar(
                    select(func.max(VisualAssetVersion.version_num)).where(
                        VisualAssetVersion.asset_id == parent_asset_id
                    )
                ) or 0
                prev_v = db.scalar(
                    select(VisualAssetVersion)
                    .where(VisualAssetVersion.asset_id == parent_asset_id)
                    .order_by(VisualAssetVersion.version_num.desc())
                )
                ver = VisualAssetVersion(
                    asset_id=parent_asset_id,
                    parent_version_id=prev_v.id if prev_v else None,
                    version_num=int(max_v) + 1,
                    storage_uri=str(dest),
                    sha256=digest,
                    byte_size=len(file_bytes),
                    params_json={**metadata, "preview_status": "preview_ready"},
                    created_by_job_id=job_id,
                    created_at=now,
                )
                db.add(ver)
                asset.storage_uri = str(dest)
                asset.sha256 = digest
                asset.byte_size = len(file_bytes)
                asset.width = width
                asset.height = height
                asset.metadata_json = {**(asset.metadata_json or {}), **metadata, "preview_status": "preview_ready"}
            return self.store.get_asset(parent_asset_id)

        meta = {**metadata, "preview_status": "preview_ready"}
        return self.store.save_bytes(
            file_bytes,
            kind="image",
            filename=filename,
            label=label,
            mime_type=mime_type,
            width=width,
            height=height,
            origin_node_id=self.node_id,
            job_id=job_id,
            metadata=meta,
            parent_asset_id=parent_asset_id,
            relation_type=relation_type,
        )

    def execute_job(self, job: dict) -> dict:
        job_id = job["job_id"]
        task_type = job["task_type"]
        payload = dict(job.get("input_payload") or {})

        def _prog(pct: float, stage: str, msg: str = "") -> None:
            self.broker.update_progress(job_id, self.node_id, pct, stage, msg)

        _prog(2.0, "preparing_prompt", "Preparing local visual request")
        raw_prompt = str(payload.get("prompt") or "")
        style_intent = str(payload.get("style_intent") or "auto")
        use_ollama_opt = bool(payload.get("enhance_prompt", True)) and task_type in (
            "text_to_image",
            "image_to_image",
            "inpaint",
            "outpaint",
        )
        enh = optimize_prompt_local(
            raw_prompt,
            requested_style=style_intent,
            negative_prompt=payload.get("negative_prompt"),
            use_ollama=use_ollama_opt,
        )
        if enh.optimizer_model:
            with session_scope(self.broker.database_url) as db:
                pr = db.scalar(select(VisualPrompt).where(VisualPrompt.job_id == job_id))
                if pr is not None:
                    pr.enhanced_prompt = enh.enhanced_prompt
                    pr.negative_prompt = enh.negative_prompt
                    pr.optimizer_model = enh.optimizer_model
                    pr.style_intent = enh.style_intent

        src_path = self._resolve_source_path(payload, "source_asset_id")
        mask_path = self._resolve_source_path(payload, "mask_asset_id")
        ref_path = self._resolve_source_path(payload, "reference_asset_id")
        parent_asset_id = (payload.get("source_asset_id") or "").strip() or None

        req = ImageGenRequest(
            prompt=enh.enhanced_prompt,
            mode=task_type,
            negative_prompt=enh.negative_prompt,
            source_image=src_path,
            mask_image=mask_path,
            reference_image=ref_path,
            width=int(payload.get("width", 1024)),
            height=int(payload.get("height", 1024)),
            steps=int(payload.get("steps", 22)),
            cfg_scale=float(payload.get("cfg_scale", 7.0)),
            denoise=float(payload.get("denoise", 0.65)),
            seed=payload.get("seed"),
            style_intent=enh.style_intent,
            model_name=payload.get("model_name"),
            extra=dict(payload.get("extra") or {}),
        )

        if task_type != "bg_remove" and not self.ensure_comfyui_running(timeout_s=45.0):
            raise RuntimeError("Local ComfyUI server could not be started on 127.0.0.1:8188.")

        start_prof = ResourceProfile(job.get("resource_profile") or "high")
        out_tmp = Path(tempfile.mkdtemp(prefix="pai_comfy_"))

        def _run_attempt(prof: ResourceProfile, opts: dict):
            low_vram = prof in (ResourceProfile.LOW_VRAM, ResourceProfile.CPU_OFFLOAD)
            scoped = ImageGenRequest(
                prompt=req.prompt,
                mode=req.mode,
                negative_prompt=req.negative_prompt,
                source_image=req.source_image,
                mask_image=req.mask_image,
                reference_image=req.reference_image,
                width=min(req.width, int(opts.get("max_dim", 1024))),
                height=min(req.height, int(opts.get("max_dim", 1024))),
                steps=req.steps if not low_vram else min(req.steps, 18),
                cfg_scale=req.cfg_scale,
                denoise=req.denoise,
                seed=req.seed,
                style_intent=req.style_intent,
                model_name=req.model_name,
                extra=req.extra,
            )
            return self.provider.run(
                scoped,
                out_tmp,
                on_progress=_prog,
                cancel_check=lambda: self.broker.is_cancel_requested(job_id),
                low_vram=low_vram,
            )

        try:
            artifacts, metrics = self.gpu_mgr.run_exclusive(
                job_id,
                model_id="comfyui_local",
                fn=_run_attempt,
                required_vram_mb=5500 if task_type != "bg_remove" else 800,
                start_profile=start_prof,
                unload_after=True,
                on_retry=lambda n, nxt, err: _prog(
                    12.0, "retrying_lower_vram", f"Attempt {n} OOM, retrying with {nxt.value}"
                ),
            )
            saved_assets: list[dict] = []
            rel_type = {
                "image_to_image": "refined_from",
                "inpaint": "inpainted_from",
                "outpaint": "outpainted_from",
                "bg_remove": "bg_removed_from",
                "upscale": "upscaled_from",
            }.get(task_type, "derived_from")

            for idx, art in enumerate(artifacts):
                data = art.path.read_bytes()
                is_refine = bool(payload.get("append_version", False)) and idx == 0
                saved = self._save_result_versioned(
                    file_bytes=data,
                    filename=art.path.name,
                    label=(raw_prompt or task_type)[:80],
                    mime_type=art.mime_type,
                    width=art.width,
                    height=art.height,
                    job_id=job_id,
                    metadata={
                        **art.metadata,
                        "style_intent": enh.style_intent,
                        "enhanced_prompt": enh.enhanced_prompt,
                        "profile": metrics.profile.value,
                    },
                    parent_asset_id=parent_asset_id,
                    relation_type=rel_type,
                    in_place_refinement=is_refine,
                )
                saved_assets.append(saved)
                try:
                    art.path.unlink(missing_ok=True)
                except Exception:
                    pass

            primary_asset = saved_assets[0]
            model_used = str(artifacts[0].metadata.get("model_id") or "sdxl")
            summary = {
                "asset_id": primary_asset["id"],
                "assets": saved_assets,
                "storage_uri": primary_asset["storage_uri"],
                "preview_status": "preview_ready",
                "model_id": model_used,
                "style_intent": enh.style_intent,
                "enhanced_prompt": enh.enhanced_prompt,
                "vram_peak_mb": metrics.vram_peak_used_mb,
                "vram_after_unload_mb": metrics.vram_after_unload_mb,
                "duration_ms": metrics.duration_ms,
                "profile_used": metrics.profile.value,
            }
            self.broker.complete_job(
                job_id,
                self.node_id,
                summary,
                model_id=model_used,
                provider_type="local_comfyui",
                profile_used=metrics.profile.value,
                vram_peak_mb=metrics.vram_peak_used_mb,
                ram_peak_mb=metrics.ram_used_mb,
                duration_ms=metrics.duration_ms,
                cpu_offload_used=metrics.cpu_offload_used,
            )
            return summary
        except InterruptedError as exc:
            self.broker.mark_cancelled_ack(job_id, self.node_id)
            raise exc
        except Exception as exc:
            self.broker.fail_job(
                job_id,
                self.node_id,
                "IMAGE_EXECUTION_ERROR",
                str(exc),
                model_id="comfyui_local",
            )
            raise
        finally:
            try:
                out_tmp.rmdir()
            except Exception:
                pass

    def poll_once(self) -> bool:
        self.register_primary_node()
        job = self.broker.claim_next_job(self.node_id, ["image_gen"])
        if not job:
            return False
        try:
            self.execute_job(job)
        except Exception:
            pass
        return True

    def run_sync(
        self,
        *,
        task_type: str,
        prompt: str = "",
        source_path: Path | None = None,
        mask_path: Path | None = None,
        width: int = 1024,
        height: int = 1024,
        steps: int = 22,
        denoise: float = 0.65,
        style_intent: str = "auto",
        enhance_prompt: bool = True,
        model_name: str | None = None,
        user_label: str = "local",
        security_mode: str = "normal",
    ) -> dict:
        """Enqueue and run a local zero-cost image task synchronously on HP Omen."""
        payload: dict[str, Any] = {
            "prompt": prompt,
            "width": width,
            "height": height,
            "steps": steps,
            "denoise": denoise,
            "style_intent": style_intent,
            "enhance_prompt": enhance_prompt,
            "model_name": model_name,
        }
        if source_path is not None:
            src_asset = self.store.save_bytes(
                source_path.read_bytes(),
                kind="image",
                filename=source_path.name,
                label=source_path.stem,
                origin_node_id=self.node_id,
            )
            payload["source_asset_id"] = src_asset["id"]
        if mask_path is not None:
            msk_asset = self.store.save_bytes(
                mask_path.read_bytes(),
                kind="mask",
                filename=mask_path.name,
                label=mask_path.stem,
                origin_node_id=self.node_id,
            )
            payload["mask_asset_id"] = msk_asset["id"]

        self.register_primary_node()
        job = self.broker.enqueue_job(
            task_type=task_type,
            input_payload=payload,
            user_label=user_label,
            security_mode=security_mode,
            target_node_id=self.node_id,
            raw_prompt=prompt or task_type,
            style_intent=style_intent,
            provider_id="comfyui_local",
            endpoint_url=self.provider.base_url,
        )
        claimed = self.broker.claim_next_job(self.node_id, ["image_gen"])
        if claimed is None or claimed["job_id"] != job["id"]:
            raise RuntimeError("Primary GPU worker busy; job queued asynchronously.")
        return self.execute_job(claimed)

    def start_background(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def _loop():
            while not self._stop.is_set():
                try:
                    worked = self.poll_once()
                    if not worked:
                        self._stop.wait(1.0)
                except Exception:
                    self._stop.wait(2.0)

        self._thread = threading.Thread(target=_loop, daemon=True, name="PrimaryImageWorker")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
