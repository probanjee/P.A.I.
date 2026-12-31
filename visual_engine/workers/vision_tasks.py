"""Shared task runners for Qwen2.5-VL understanding and SAM 2.1 2D segmentation."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from visual_engine.config import VISUAL_ENGINE_RELEASE, get_config
from visual_engine.providers.base import (
    SegmentationRequest,
    SegmentationResult,
    VisionUnderstandingRequest,
)
from visual_engine.providers.sam2 import SAM2SegmentProvider
from visual_engine.providers.vision_qwen import QwenVLUnderstandProvider

ProgressFn = Callable[[float, str, str], None]


def run_understand_task(
    image_path: Path,
    payload: dict[str, Any],
    *,
    node_id: str,
    on_progress: ProgressFn | None = None,
    provider: QwenVLUnderstandProvider | None = None,
) -> dict[str, Any]:
    """Run local zero-cost Qwen2.5-VL 3B image analysis."""
    cfg = get_config()
    vlm = provider or QwenVLUnderstandProvider(ollama_url=cfg.ollama_url)
    req = VisionUnderstandingRequest(
        image_path=image_path,
        question=str(payload.get("question") or "Describe this image in detail and identify visible objects."),
        enhance_prompt=payload.get("enhance_prompt"),
    )
    res = vlm.analyze(req, on_progress=on_progress)
    model_id = str((res.raw_response or {}).get("model_id") or "qwen2.5vl:3b")
    return {
        "release": VISUAL_ENGINE_RELEASE,
        "node_id": node_id,
        "model_id": model_id,
        "scope": "image_understanding",
        "source_asset_id": payload.get("source_asset_id") or payload.get("asset_id"),
        "summary": res.summary,
        "objects": list(res.objects),
        "suggested_prompt": res.suggested_prompt,
        "raw_response": res.raw_response,
    }


def run_segment_task(
    image_path: Path,
    payload: dict[str, Any],
    *,
    out_dir: Path,
    low_vram: bool = False,
    force_cpu: bool = False,
    on_progress: ProgressFn | None = None,
    provider: SAM2SegmentProvider | None = None,
) -> tuple[SegmentationResult, dict[str, Any]]:
    """Run local zero-cost SAM 2.1 small 2D segmentation (masks & cutouts only)."""
    cfg = get_config()
    sam = provider or SAM2SegmentProvider(sam2_dir=cfg.sam2_dir)

    raw_points = payload.get("points") or []
    points: list[tuple[float, float, int]] = []
    for pt in raw_points:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            points.append((float(pt[0]), float(pt[1]), int(pt[2]) if len(pt) > 2 else 1))

    raw_boxes = payload.get("boxes") or []
    boxes: list[tuple[float, float, float, float]] = []
    for bx in raw_boxes:
        if isinstance(bx, (list, tuple)) and len(bx) >= 4:
            boxes.append((float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3])))

    auto_everything = bool(payload.get("auto_everything", False)) or (not points and not boxes)
    max_masks = int(payload.get("max_masks", 8))

    req = SegmentationRequest(
        image_path=image_path,
        points=points,
        boxes=boxes,
        auto_everything=auto_everything,
    )
    seg_res = sam.segment(
        req,
        out_dir,
        on_progress=on_progress,
        low_vram=low_vram,
        force_cpu=force_cpu,
        max_masks=max_masks,
    )
    ov_meta = seg_res.overlay_image.metadata if seg_res.overlay_image else {}
    summary = {
        "release": VISUAL_ENGINE_RELEASE,
        "model_id": "sam2.1_hiera_small",
        "scope": "2d_mask_only",
        "has_3d_decomposition": False,  # Honest reporting: 2D SAM masks are not 3D components
        "segment_count": len(seg_res.segments_meta),
        "segments": seg_res.segments_meta,
        "cuda_peak_mb": int(ov_meta.get("cuda_peak_mb", 0)),
        "device_used": str(ov_meta.get("device_used") or "cuda"),
    }
    return seg_res, summary
