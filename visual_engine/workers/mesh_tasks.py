"""Shared task runners for Image-to-3D reconstruction and Blender mesh processing."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from visual_engine.config import VISUAL_ENGINE_RELEASE, get_config
from visual_engine.providers.base import MeshProcessRequest, Reconstruction3DRequest
from visual_engine.providers.blender_proc import BlenderMeshProcessor
from visual_engine.providers.recon_3d import ZeroCost3DReconProvider

ProgressFn = Callable[[float, str, str], None]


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
    """Run headless Blender validation, normalization, connected-island check & export."""
    blender = blender_provider or BlenderMeshProcessor()
    ops = list(payload.get("operations") or ["validate", "normalize"])
    if payload.get("separate_islands") and "separate_islands" not in ops:
        ops.append("separate_islands")
    formats = list(payload.get("export_formats") or ["glb", "obj", "stl"])

    bl_res = blender.process(
        MeshProcessRequest(
            mesh_path=mesh_path,
            operations=ops,
            target_faces=payload.get("target_faces"),
            export_formats=formats,
        ),
        out_dir,
        on_progress=on_progress,
    )
    summary: dict[str, Any] = {
        "release": VISUAL_ENGINE_RELEASE,
        "model_id": "blender-headless",
        "has_rigging": False,
        "has_semantic_decomposition": False,
        "decomposition_method": bl_res.decomposition_method,
        "hierarchy": bl_res.hierarchy,
        "validation": bl_res.validation,
    }
    return summary, bl_res.output_paths
