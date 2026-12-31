"""HP Omen (RTX 5050 8 GB) primary image generation worker & asset history manager."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import func, select

from visual_engine.config import VISUAL_ENGINE_RELEASE, ZERO_COST_MODE, get_config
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
from visual_engine.providers.blender_proc import BlenderMeshProcessor
from visual_engine.providers.comfyui import ComfyUIImageProvider
from visual_engine.providers.recon_3d import ZeroCost3DReconProvider
from visual_engine.providers.rigging import BlenderRiggingInspector
from visual_engine.providers.sam2 import SAM2SegmentProvider
from visual_engine.providers.vision_qwen import QwenVLUnderstandProvider
from visual_engine.queue.broker import RedisVisualBroker
from visual_engine.workers.mesh_tasks import (
    UnsupportedAutoRigError,
    run_mesh_process_task,
    run_reconstruct_3d_task,
    run_rig_inspect_task,
)
from visual_engine.workers.vision_tasks import run_segment_task, run_understand_task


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
        vlm_provider: QwenVLUnderstandProvider | None = None,
        sam2_provider: SAM2SegmentProvider | None = None,
        recon_provider: ZeroCost3DReconProvider | None = None,
        blender_provider: BlenderMeshProcessor | None = None,
        rig_provider: BlenderRiggingInspector | None = None,
        allow_local_vision_fallback: bool = True,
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
        self.vlm_provider = vlm_provider or QwenVLUnderstandProvider(ollama_url=cfg.ollama_url)
        self.sam2_provider = sam2_provider or SAM2SegmentProvider(sam2_dir=cfg.sam2_dir)
        self.recon_provider = recon_provider or ZeroCost3DReconProvider()
        self.blender_provider = blender_provider or BlenderMeshProcessor(blender_exe=cfg.blender_exe)
        self.rig_provider = rig_provider or BlenderRiggingInspector(blender_exe=cfg.blender_exe)
        self.allow_local_vision_fallback = bool(allow_local_vision_fallback)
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

        # Wait briefly before spawning if ComfyUI already binds 8188 (e.g. during GC/model unload).
        import socket

        def _port_open(host: str = "127.0.0.1", port: int = 8188) -> bool:
            try:
                with socket.create_connection((host, port), timeout=1.0):
                    return True
            except OSError:
                return False

        if _port_open():
            busy_deadline = time.monotonic() + min(15.0, float(timeout_s))
            while time.monotonic() < busy_deadline:
                if self.provider.health().get("ok"):
                    return True
                time.sleep(0.75)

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
            "--disable-auto-launch",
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

    def _online_secondary_caps(self) -> set[str]:
        """Capabilities currently covered by online secondary nodes (e.g. Lenovo)."""
        try:
            self.broker.reclaim_stale_nodes()
        except Exception:
            pass
        caps: set[str] = set()
        with session_scope(self.broker.database_url) as db:
            rows = db.scalars(
                select(VisualNode).where(
                    VisualNode.role == "secondary",
                    VisualNode.status == "online",
                )
            ).all()
            for r in rows:
                for c in (r.capabilities_json or {}).get("capabilities", []):
                    caps.add(str(c))
        return caps

    def _active_primary_caps(self) -> list[str]:
        caps = ["image_gen"]
        if self.allow_local_vision_fallback:
            sec_caps = self._online_secondary_caps()
            if "vlm" not in sec_caps:
                caps.append("vlm")
            if "segment" not in sec_caps:
                caps.append("segment")
            if "mesh_3d" not in sec_caps:
                caps.append("mesh_3d")
            if "mesh_proc" not in sec_caps:
                caps.append("mesh_proc")
        return caps

    def register_primary_node(self) -> None:
        snap = self.probe.snapshot()
        health = self.provider.health()
        ckpts = health.get("checkpoints") or []
        active_caps = self._active_primary_caps()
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
            node.capabilities_json = {"capabilities": active_caps}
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

    def _execute_understand_job(self, job_id: str, payload: dict, _prog) -> dict:
        res_holder: dict[str, Any] = {}
        try:
            src_path = self._resolve_source_path(payload, "source_asset_id")
            if not src_path or not src_path.is_file():
                raise FileNotFoundError("understand job requires a valid source_asset_id or source_path.")

            def _run_vlm(prof: ResourceProfile, opts: dict):
                # Evict ComfyUI checkpoints before loading Ollama Qwen2.5-VL on shared 8 GB GPU
                self.provider.unload_models()
                return run_understand_task(
                    src_path,
                    payload,
                    node_id=self.node_id,
                    on_progress=_prog,
                    provider=self.vlm_provider,
                )

            summary, metrics = self.gpu_mgr.run_exclusive(
                job_id,
                model_id="qwen2.5vl_local",
                fn=_run_vlm,
                required_vram_mb=3200,
                start_profile=ResourceProfile.BALANCED,
                unload_after=True,
            )
            summary["vram_peak_mb"] = max(0, int(metrics.vram_peak_used_mb))
            summary["vram_after_unload_mb"] = int(metrics.vram_after_unload_mb)
            summary["duration_ms"] = int(metrics.duration_ms)
            summary["profile_used"] = metrics.profile.value
            res_holder.update(summary)
            self.broker.complete_job(
                job_id,
                self.node_id,
                summary,
                model_id=str(summary.get("model_id") or "qwen2.5vl:3b"),
                provider_type="local_ollama_vlm",
                profile_used=metrics.profile.value,
                vram_peak_mb=metrics.vram_peak_used_mb,
                ram_peak_mb=metrics.ram_used_mb,
                duration_ms=metrics.duration_ms,
                cpu_offload_used=metrics.cpu_offload_used,
            )
            return res_holder
        except Exception as exc:
            self.broker.fail_job(job_id, self.node_id, "VLM_EXECUTION_ERROR", str(exc), model_id="qwen2.5vl:3b")
            raise

    def _execute_segment_job(self, job_id: str, payload: dict, _prog) -> dict:
        out_tmp = Path(tempfile.mkdtemp(prefix="pai_sam2_"))
        try:
            src_path = self._resolve_source_path(payload, "source_asset_id")
            if not src_path or not src_path.is_file():
                raise FileNotFoundError("segment job requires a valid source_asset_id or source_path.")
            parent_asset_id = (payload.get("source_asset_id") or "").strip() or None

            def _run_sam(prof: ResourceProfile, opts: dict):
                self.provider.unload_models()
                low_vram = prof in (ResourceProfile.LOW_VRAM, ResourceProfile.CPU_OFFLOAD)
                return run_segment_task(
                    src_path,
                    payload,
                    out_dir=out_tmp,
                    low_vram=low_vram,
                    force_cpu=(prof == ResourceProfile.CPU_OFFLOAD),
                    on_progress=_prog,
                    provider=self.sam2_provider,
                )

            (seg_res, base_sum), metrics = self.gpu_mgr.run_exclusive(
                job_id,
                model_id="sam2_local",
                fn=_run_sam,
                required_vram_mb=2200,
                start_profile=ResourceProfile.HIGH,
                unload_after=True,
            )
            mask_assets: list[dict] = []
            cutout_assets: list[dict] = []
            overlay_asset: dict | None = None

            if seg_res.overlay_image and seg_res.overlay_image.path.is_file():
                overlay_asset = self.store.save_bytes(
                    seg_res.overlay_image.path.read_bytes(),
                    kind="image",
                    filename=seg_res.overlay_image.path.name,
                    label=f"sam2_overlay ({base_sum['segment_count']})",
                    mime_type="image/png",
                    width=seg_res.overlay_image.width,
                    height=seg_res.overlay_image.height,
                    origin_node_id=self.node_id,
                    job_id=job_id,
                    metadata={**seg_res.overlay_image.metadata, "preview_status": "preview_ready"},
                    parent_asset_id=parent_asset_id,
                    relation_type="segmented_from",
                )

            for m_art, c_art in zip(seg_res.masks, seg_res.cutouts):
                m_saved = self.store.save_bytes(
                    m_art.path.read_bytes(),
                    kind="mask",
                    filename=m_art.path.name,
                    label=f"segment_mask_{m_art.metadata.get('segment_index', 0)}",
                    mime_type="image/png",
                    width=m_art.width,
                    height=m_art.height,
                    origin_node_id=self.node_id,
                    job_id=job_id,
                    metadata=m_art.metadata,
                    parent_asset_id=parent_asset_id,
                    relation_type="segmented_from",
                )
                c_saved = self.store.save_bytes(
                    c_art.path.read_bytes(),
                    kind="image",
                    filename=c_art.path.name,
                    label=f"segment_cutout_{c_art.metadata.get('segment_index', 0)}",
                    mime_type="image/png",
                    width=c_art.width,
                    height=c_art.height,
                    origin_node_id=self.node_id,
                    job_id=job_id,
                    metadata=c_art.metadata,
                    parent_asset_id=parent_asset_id,
                    relation_type="segmented_from",
                )
                mask_assets.append(m_saved)
                cutout_assets.append(c_saved)

            primary_out = overlay_asset or (cutout_assets[0] if cutout_assets else mask_assets[0])
            summary = {
                **base_sum,
                "release": VISUAL_ENGINE_RELEASE,
                "node_id": self.node_id,
                "asset_id": primary_out["id"],
                "storage_uri": primary_out["storage_uri"],
                "overlay_asset_id": overlay_asset["id"] if overlay_asset else None,
                "masks": mask_assets,
                "cutouts": cutout_assets,
                "vram_peak_mb": max(int(base_sum.get("cuda_peak_mb", 0)), int(metrics.vram_peak_used_mb)),
                "vram_after_unload_mb": int(metrics.vram_after_unload_mb),
                "duration_ms": int(metrics.duration_ms),
                "profile_used": metrics.profile.value,
            }
            self.broker.complete_job(
                job_id,
                self.node_id,
                summary,
                model_id="sam2.1_hiera_small",
                provider_type="local_sam2",
                profile_used=metrics.profile.value,
                vram_peak_mb=summary["vram_peak_mb"],
                ram_peak_mb=metrics.ram_used_mb,
                duration_ms=metrics.duration_ms,
                cpu_offload_used=metrics.cpu_offload_used,
            )
            return summary
        except Exception as exc:
            self.broker.fail_job(job_id, self.node_id, "SAM2_EXECUTION_ERROR", str(exc), model_id="sam2.1_hiera_small")
            raise
        finally:
            shutil.rmtree(out_tmp, ignore_errors=True)

    def _save_mesh_artifacts(
        self,
        *,
        exported_files: dict[str, Path],
        base_summary: dict[str, Any],
        source_asset_id: str | None,
        job_id: str,
        relation_type: str,
        model_id: str,
    ) -> tuple[dict[str, Any], dict[str, dict]]:
        saved_by_fmt: dict[str, dict] = {}
        mime_map = {
            "glb": "model/gltf-binary",
            "obj": "model/obj",
            "stl": "model/stl",
        }
        for fmt, fpath in exported_files.items():
            if not fpath.is_file():
                continue
            saved_by_fmt[fmt] = self.store.save_bytes(
                fpath.read_bytes(),
                kind="mesh" if fmt == "glb" else "export",
                filename=f"model_{fmt}.{fmt}",
                label=f"{model_id} ({fmt.upper()})",
                mime_type=mime_map.get(fmt, "application/octet-stream"),
                origin_node_id=self.node_id,
                job_id=job_id,
                metadata={
                    "preview_status": "preview_ready",
                    "format": fmt,
                    "model_id": model_id,
                    "has_rigging": bool(base_summary.get("has_rigging", False)),
                    "has_semantic_decomposition": False,
                    "decomposition_method": base_summary.get("decomposition_method", "geometric_connected_islands_only"),
                    "bones": list(base_summary.get("bones") or []),
                    "hierarchy": base_summary.get("hierarchy", []),
                    "validation": base_summary.get("validation", {}),
                },
                parent_asset_id=source_asset_id,
                relation_type=relation_type,
            )
        primary = saved_by_fmt.get("glb") or next(iter(saved_by_fmt.values()))
        return primary, saved_by_fmt

    def _execute_reconstruct_3d_job(self, job_id: str, payload: dict, _prog) -> dict:
        out_tmp = Path(tempfile.mkdtemp(prefix="pai_3d_"))
        try:
            src_path = self._resolve_source_path(payload, "source_asset_id")
            if not src_path or not src_path.is_file():
                raise FileNotFoundError("reconstruct_3d job requires a valid source_asset_id or source_path.")
            source_aid = (payload.get("source_asset_id") or "").strip() or None

            def _run_3d(prof: ResourceProfile, opts: dict):
                self.provider.unload_models()
                low_vram = prof in (ResourceProfile.LOW_VRAM, ResourceProfile.CPU_OFFLOAD)
                return run_reconstruct_3d_task(
                    src_path,
                    payload,
                    out_dir=out_tmp,
                    low_vram=low_vram,
                    force_cpu=(prof == ResourceProfile.CPU_OFFLOAD),
                    on_progress=_prog,
                    recon_provider=self.recon_provider,
                    blender_provider=self.blender_provider,
                )

            try:
                start_prof = ResourceProfile(payload.get("resource_profile") or "high")
            except ValueError:
                start_prof = ResourceProfile.HIGH

            (base_sum, exported_files), metrics = self.gpu_mgr.run_exclusive(
                job_id,
                model_id="local_3d_recon",
                fn=_run_3d,
                required_vram_mb=5000,
                start_profile=start_prof,
                unload_after=True,
                on_retry=lambda n, nxt, err: _prog(
                    12.0, "retrying_lower_vram", f"3D attempt {n} OOM, retrying with {nxt.value}"
                ),
            )
            primary, saved_by_fmt = self._save_mesh_artifacts(
                exported_files=exported_files,
                base_summary=base_sum,
                source_asset_id=source_aid,
                job_id=job_id,
                relation_type="reconstructed_from",
                model_id=str(base_sum.get("model_id") or "stabilityai/TripoSR"),
            )
            vram_peak = max(int(base_sum.get("cuda_peak_mb") or 0), int(metrics.vram_peak_used_mb))
            summary = {
                **base_sum,
                "node_id": self.node_id,
                "asset_id": primary["id"],
                "storage_uri": primary["storage_uri"],
                "exports": saved_by_fmt,
                "vram_peak_mb": vram_peak,
                "vram_after_unload_mb": int(metrics.vram_after_unload_mb),
                "duration_ms": int(metrics.duration_ms),
                "profile_used": metrics.profile.value,
            }
            self.broker.complete_job(
                job_id,
                self.node_id,
                summary,
                model_id=str(base_sum.get("model_id") or "stabilityai/TripoSR"),
                provider_type="local_3d_triposr",
                profile_used=metrics.profile.value,
                vram_peak_mb=vram_peak,
                ram_peak_mb=metrics.ram_used_mb,
                duration_ms=metrics.duration_ms,
                cpu_offload_used=metrics.cpu_offload_used,
            )
            return summary
        except Exception as exc:
            self.broker.fail_job(job_id, self.node_id, "RECONSTRUCT_3D_ERROR", str(exc), model_id="local_3d_recon")
            raise
        finally:
            shutil.rmtree(out_tmp, ignore_errors=True)

    def _execute_mesh_process_job(self, job_id: str, payload: dict, _prog) -> dict:
        out_tmp = Path(tempfile.mkdtemp(prefix="pai_blender_"))
        t0 = time.monotonic()
        try:
            src_path = self._resolve_source_path(payload, "source_asset_id")
            if not src_path or not src_path.is_file():
                raise FileNotFoundError("mesh_process job requires a valid source_asset_id or source_path.")
            source_aid = (payload.get("source_asset_id") or "").strip() or None
            base_sum, exported_files = run_mesh_process_task(
                src_path,
                payload,
                out_dir=out_tmp,
                on_progress=_prog,
                blender_provider=self.blender_provider,
            )
            primary, saved_by_fmt = self._save_mesh_artifacts(
                exported_files=exported_files,
                base_summary=base_sum,
                source_asset_id=source_aid,
                job_id=job_id,
                relation_type="processed_from",
                model_id="blender-headless",
            )
            dur_ms = int((time.monotonic() - t0) * 1000)
            summary = {
                **base_sum,
                "node_id": self.node_id,
                "asset_id": primary["id"],
                "storage_uri": primary["storage_uri"],
                "exports": saved_by_fmt,
                "duration_ms": dur_ms,
                "vram_peak_mb": 0,
            }
            self.broker.complete_job(
                job_id,
                self.node_id,
                summary,
                model_id="blender-headless",
                provider_type="blender_headless",
                profile_used="balanced",
                vram_peak_mb=0,
                duration_ms=dur_ms,
            )
            return summary
        except Exception as exc:
            self.broker.fail_job(job_id, self.node_id, "MESH_PROCESS_ERROR", str(exc), model_id="blender-headless")
            raise
        finally:
            shutil.rmtree(out_tmp, ignore_errors=True)

    def _execute_rig_inspect_job(self, job_id: str, payload: dict, _prog) -> dict:
        t0 = time.monotonic()
        try:
            src_path = self._resolve_source_path(payload, "source_asset_id")
            if not src_path or not src_path.is_file():
                raise FileNotFoundError("rig_inspect job requires a valid source_asset_id or source_path.")
            summary = run_rig_inspect_task(
                src_path,
                payload,
                on_progress=_prog,
                rig_provider=self.rig_provider,
            )
            dur_ms = int((time.monotonic() - t0) * 1000)
            summary["node_id"] = self.node_id
            summary["duration_ms"] = dur_ms
            summary["vram_peak_mb"] = 0
            self.broker.complete_job(
                job_id,
                self.node_id,
                summary,
                model_id="blender-rigify-inspector",
                provider_type="blender_headless",
                profile_used="balanced",
                vram_peak_mb=0,
                duration_ms=dur_ms,
            )
            return summary
        except UnsupportedAutoRigError as exc:
            self.broker.fail_job(job_id, self.node_id, exc.error_code, str(exc), model_id="blender-rigify-inspector")
            raise
        except Exception as exc:
            self.broker.fail_job(job_id, self.node_id, "RIG_INSPECT_ERROR", str(exc), model_id="blender-rigify-inspector")
            raise

    def execute_job(self, job: dict) -> dict:
        job_id = job["job_id"]
        task_type = job["task_type"]
        payload = dict(job.get("input_payload") or {})

        def _prog(pct: float, stage: str, msg: str = "") -> None:
            self.broker.update_progress(job_id, self.node_id, pct, stage, msg)

        if task_type == "understand":
            return self._execute_understand_job(job_id, payload, _prog)
        if task_type == "segment":
            return self._execute_segment_job(job_id, payload, _prog)
        if task_type == "reconstruct_3d":
            return self._execute_reconstruct_3d_job(job_id, payload, _prog)
        if task_type == "mesh_process":
            return self._execute_mesh_process_job(job_id, payload, _prog)
        if task_type == "rig_inspect":
            return self._execute_rig_inspect_job(job_id, payload, _prog)

        out_tmp = Path(tempfile.mkdtemp(prefix="pai_comfy_"))
        try:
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
            shutil.rmtree(out_tmp, ignore_errors=True)

    def poll_once(self) -> bool:
        self.register_primary_node()
        job = self.broker.claim_next_job(self.node_id, self._active_primary_caps())
        if not job:
            return False
        try:
            self.execute_job(job)
        except Exception as exc:
            import traceback
            print(f"[VisualWorker] Job {job.get('job_id')} failed: {exc}")
            traceback.print_exc()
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
