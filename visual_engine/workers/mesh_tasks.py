"""Shared task runners for Image-to-3D reconstruction and Blender mesh processing."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from visual_engine.config import VISUAL_ENGINE_RELEASE, get_config
from visual_engine.providers.base import MeshProcessRequest, Reconstruction3DRequest, RigInspectRequest
from visual_engine.providers.blender_proc import BlenderMeshProcessor
from visual_engine.providers.recon_3d import ZeroCost3DReconProvider
from visual_engine.providers.rigging import BlenderRiggingInspector

ProgressFn = Callable[[float, str, str], None]


class UnsupportedAutoRigError(RuntimeError):
    """Raised when an un-jointed static mesh is asked for fake automatic rigging."""

    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code


def run_reconstruct_3d_task(
    image_path: Path,
    payload: dict[str, Any],
    *,
    out_dir: Path,
    low_vram: bool = False,
    force_cpu: bool = False,
    on_progress: ProgressFn | None = None,
    recon_provider: ZeroCost3DReconProvider | None = None,
    blender_provider: BlenderMeshProcessor | None = None,
) -> tuple[dict[str, Any], dict[str, Path]]:
    """Run SF3D/TripoSR 3D reconstruction + headless Blender validation & GLB normalization."""
    recon = recon_provider or ZeroCost3DReconProvider()
    blender = blender_provider or BlenderMeshProcessor()

    mc_res = 160 if low_vram else int(payload.get("mc_resolution", 224))
    chunk = 4096 if low_vram else int(payload.get("chunk_size", 8192))

    req = Reconstruction3DRequest(
        image_path=image_path,
        foreground_ratio=float(payload.get("foreground_ratio", 0.85)),
        texture_resolution=int(payload.get("texture_resolution", 1024)),
        remesh_option=str(payload.get("remesh_option", "none")),
        fallback_allowed=bool(payload.get("fallback_allowed", True)),
    )
    res_3d = recon.reconstruct(
        req,
        out_dir,
        on_progress=on_progress,
        mc_resolution=mc_res,
        chunk_size=chunk,
        force_cpu=force_cpu,
        prefer_triposr=bool(payload.get("prefer_triposr", False)),
    )

    exported_files: dict[str, Path] = {"glb": res_3d.mesh_path}
    hierarchy: list[dict[str, Any]] = []
    validation: dict[str, Any] = {
        "vertex_count": res_3d.metadata.get("vertex_count", 0),
        "face_count": res_3d.metadata.get("face_count", 0),
    }

    if blender.health().get("ok"):
        if on_progress:
            on_progress(75.0, "blender_validate", "Validating & exporting GLB with headless Blender")
        ops = list(payload.get("operations") or ["validate", "normalize"])
        if payload.get("separate_islands"):
            ops.append("separate_islands")
        formats = list(payload.get("export_formats") or ["glb"])
        bl_res = blender.process(
            MeshProcessRequest(
                mesh_path=res_3d.mesh_path,
                operations=ops,
                target_faces=payload.get("target_faces"),
                export_formats=formats,
            ),
            out_dir,
            on_progress=on_progress,
        )
        exported_files.update(bl_res.output_paths)
        hierarchy = bl_res.hierarchy
        validation = bl_res.validation

    summary: dict[str, Any] = {
        "release": VISUAL_ENGINE_RELEASE,
        "model_id": res_3d.model_used,
        "fallback_reason": res_3d.metadata.get("fallback_reason"),
        "device_used": res_3d.metadata.get("device", "cuda:0"),
        "cuda_peak_mb": int(res_3d.metadata.get("cuda_peak_mb") or 0),
        "mc_resolution": int(res_3d.metadata.get("mc_resolution") or mc_res),
        "has_rigging": False,
        "has_semantic_decomposition": False,
        "decomposition_method": "geometric_connected_islands_only",
        "hierarchy": hierarchy,
        "validation": validation,
    }
    return summary, exported_files


def run_mesh_process_task(
    mesh_path: Path,
    payload: dict[str, Any],
    *,
    out_dir: Path,
    on_progress: ProgressFn | None = None,
    blender_provider: BlenderMeshProcessor | None = None,
) -> tuple[dict[str, Any], dict[str, Path]]:
    """Run headless Blender validation, normalization, connected-island check, explode & export."""
    blender = blender_provider or BlenderMeshProcessor()
    ops = list(payload.get("operations") or ["validate", "normalize"])
    explode_factor = float(payload.get("explode_factor") or 0.0)
    if (payload.get("separate_islands") or explode_factor > 0.0) and "separate_islands" not in ops:
        ops.append("separate_islands")
    if explode_factor > 0.0 and "explode_islands" not in ops:
        ops.append("explode_islands")
    formats = list(payload.get("export_formats") or ["glb", "obj", "stl"])

    bl_res = blender.process(
        MeshProcessRequest(
            mesh_path=mesh_path,
            operations=ops,
            target_faces=payload.get("target_faces"),
            export_formats=formats,
            explode_factor=explode_factor,
        ),
        out_dir,
        on_progress=on_progress,
    )
    summary: dict[str, Any] = {
        "release": VISUAL_ENGINE_RELEASE,
        "model_id": "blender-headless",
        "has_rigging": bool(bl_res.is_rigged),
        "has_semantic_decomposition": False,
        "decomposition_method": bl_res.decomposition_method,
        "explode_factor": explode_factor,
        "bones": list(bl_res.bones or []),
        "hierarchy": bl_res.hierarchy,
        "validation": bl_res.validation,
    }
    return summary, bl_res.output_paths


def run_rig_inspect_task(
    mesh_path: Path,
    payload: dict[str, Any],
    *,
    on_progress: ProgressFn | None = None,
    rig_provider: BlenderRiggingInspector | None = None,
) -> dict[str, Any]:
    """Run headless Blender Rigify/armature inspection with explicit static-scan non-fabrication gate."""
    inspector = rig_provider or BlenderRiggingInspector()
    mode = str(payload.get("mode") or "inspect").strip().lower()
    labels = list(payload.get("anatomical_labels") or [])
    res = inspector.inspect(
        RigInspectRequest(
            mesh_path=mesh_path,
            mode=mode,
            anatomical_labels=labels,
        ),
        on_progress=on_progress,
    )
    if not res.ok:
        raise UnsupportedAutoRigError(
            res.error_code or "UNSUPPORTED_AUTO_RIG_FOR_STATIC_SCAN",
            res.message,
        )
    return {
        "release": VISUAL_ENGINE_RELEASE,
        "model_id": "blender-rigify-inspector",
        "has_rigging": res.has_rigging,
        "has_armature": res.has_armature,
        "rigify_available": res.rigify_available,
        "armature_count": res.armature_count,
        "bone_count": res.bone_count,
        "bones": res.bones,
        "vertex_group_count": res.vertex_group_count,
        "anatomical_overlay": res.anatomical_overlay,
        "message": res.message,
        "metadata": res.metadata,
    }
