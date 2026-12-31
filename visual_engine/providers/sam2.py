"""Local zero-cost SAM 2.1 small segmentation provider (2D masks & RGBA cutouts only)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from PIL import Image

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.providers.base import (
    AssetArtifact,
    ProgressCallback,
    ProviderCapability,
    ProviderMetadata,
    SegmentationProvider,
    SegmentationRequest,
    SegmentationResult,
)

_WORKER_SEGMENT_SCRIPT = r"""
import gc
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw

spec_path = Path(sys.argv[1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

image_path = Path(spec["image_path"])
out_dir = Path(spec["output_dir"])
out_dir.mkdir(parents=True, exist_ok=True)
ckpt_path = Path(spec["checkpoint_path"])
cfg_override = spec.get("config_path") or ""
low_vram = bool(spec.get("low_vram", False))
max_masks = int(spec.get("max_masks", 8))

from sam2.build_sam import build_sam2
from sam2.sam2_image_predictor import SAM2ImagePredictor
from sam2.automatic_mask_generator import SAM2AutomaticMaskGenerator

device = "cuda" if torch.cuda.is_available() and not bool(spec.get("force_cpu", False)) else "cpu"
if device == "cuda":
    torch.cuda.reset_peak_memory_stats()

img_pil = Image.open(image_path).convert("RGB")
img_np = np.array(img_pil)
h_img, w_img = img_np.shape[:2]

# Prefer package-bundled sam2.1 config name so Hydra's default pkg:// search resolves cleanly
cfg_name = "configs/sam2.1/sam2.1_hiera_s.yaml"
model = None
try:
    model = build_sam2(cfg_name, str(ckpt_path), device=device)
except Exception:
    if cfg_override and Path(cfg_override).is_file():
        model = build_sam2(str(cfg_override), str(ckpt_path), device=device)
    else:
        raise

points = spec.get("points") or []
boxes = spec.get("boxes") or []
auto_mode = bool(spec.get("auto_everything", False)) or (not points and not boxes)

segments = []

def _mask_bbox(mask_bool: np.ndarray) -> list[int]:
    ys, xs = np.where(mask_bool)
    if len(xs) == 0:
        return [0, 0, 0, 0]
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return [x0, y0, x1 - x0 + 1, y1 - y0 + 1]

with torch.inference_mode():
    amp_ctx = (
        torch.autocast("cuda", dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16)
        if device == "cuda"
        else torch.autocast("cpu", enabled=False)
    )
    with amp_ctx:
        if auto_mode and not points and not boxes:
            pps = 16 if low_vram else 20
            gen = SAM2AutomaticMaskGenerator(
                model,
                points_per_side=pps,
                points_per_batch=32 if low_vram else 64,
                pred_iou_thresh=0.75,
                stability_score_thresh=0.82,
                min_mask_region_area=max(64, int(w_img * h_img * 0.002)),
            )
            raw_masks = gen.generate(img_np)
            raw_masks.sort(
                key=lambda d: (
                    float(d.get("predicted_iou", 0.0))
                    * float(d.get("stability_score", 0.0))
                    * min(float(d.get("area", 0)) / max(1, w_img * h_img), 0.12)
                ),
                reverse=True,
            )
            for item in raw_masks[:max_masks]:
                seg = np.asarray(item["segmentation"], dtype=bool)
                segments.append({
                    "mask": seg,
                    "bbox_xywh": [int(v) for v in item.get("bbox", _mask_bbox(seg))],
                    "area_px": int(item.get("area", int(seg.sum()))),
                    "iou_score": round(float(item.get("predicted_iou", 0.0)), 4),
                    "stability_score": round(float(item.get("stability_score", 0.0)), 4),
                    "prompt_mode": "auto_everything",
                })
        else:
            predictor = SAM2ImagePredictor(model)
            predictor.set_image(img_np)
            if points:
                pt_coords = np.array([[float(p[0]), float(p[1])] for p in points], dtype=np.float32)
                pt_labels = np.array([int(p[2]) if len(p) > 2 else 1 for p in points], dtype=np.int32)
                masks_out, scores_out, _ = predictor.predict(
                    point_coords=pt_coords,
                    point_labels=pt_labels,
                    multimask_output=True,
                )
                best = int(np.argmax(scores_out))
                seg = np.asarray(masks_out[best], dtype=bool)
                segments.append({
                    "mask": seg,
                    "bbox_xywh": _mask_bbox(seg),
                    "area_px": int(seg.sum()),
                    "iou_score": round(float(scores_out[best]), 4),
                    "stability_score": round(float(scores_out[best]), 4),
                    "prompt_mode": "points",
                })
            for b in boxes[:max_masks]:
                box_np = np.array([float(b[0]), float(b[1]), float(b[2]), float(b[3])], dtype=np.float32)
                masks_out, scores_out, _ = predictor.predict(
                    box=box_np[None, :],
                    multimask_output=False,
                )
                seg = np.asarray(masks_out[0], dtype=bool)
                segments.append({
                    "mask": seg,
                    "bbox_xywh": _mask_bbox(seg),
                    "area_px": int(seg.sum()),
                    "iou_score": round(float(scores_out[0]), 4),
                    "stability_score": round(float(scores_out[0]), 4),
                    "prompt_mode": "box",
                })

cuda_peak_mb = int(torch.cuda.max_memory_allocated() // (1024 * 1024)) if device == "cuda" else 0
del model
gc.collect()
if device == "cuda":
    torch.cuda.empty_cache()

palette = [
    (64, 196, 255),
    (255, 112, 67),
    (102, 187, 106),
    (255, 202, 40),
    (171, 71, 188),
    (239, 83, 80),
    (38, 166, 154),
    (92, 107, 192),
]

overlay_rgba = img_pil.convert("RGBA")
draw = ImageDraw.Draw(overlay_rgba)

out_items = []
for idx, seg_info in enumerate(segments):
    mask_bool = seg_info["mask"]
    alpha = (mask_bool.astype(np.uint8)) * 255
    mask_img = Image.fromarray(alpha, mode="L")
    cutout_np = np.zeros((h_img, w_img, 4), dtype=np.uint8)
    cutout_np[:, :, :3] = img_np
    cutout_np[:, :, 3] = alpha
    cutout_img = Image.fromarray(cutout_np, mode="RGBA")

    tag = f"{idx}_{spec['run_tag']}"
    m_path = out_dir / f"sam2_mask_{tag}.png"
    c_path = out_dir / f"sam2_cutout_{tag}.png"
    mask_img.save(m_path, "PNG")
    cutout_img.save(c_path, "PNG")

    col = palette[idx % len(palette)]
    tint = np.zeros((h_img, w_img, 4), dtype=np.uint8)
    tint[mask_bool] = (col[0], col[1], col[2], 95)
    overlay_rgba = Image.alpha_composite(overlay_rgba, Image.fromarray(tint, mode="RGBA"))
    draw = ImageDraw.Draw(overlay_rgba)
    bx, by, bw, bh = seg_info["bbox_xywh"]
    if bw > 0 and bh > 0:
        draw.rectangle([bx, by, bx + bw, by + bh], outline=(col[0], col[1], col[2], 230), width=2)

    out_items.append({
        "segment_index": idx,
        "mask_path": str(m_path),
        "cutout_path": str(c_path),
        "bbox_xywh": seg_info["bbox_xywh"],
        "area_px": seg_info["area_px"],
        "area_ratio": round(float(seg_info["area_px"]) / max(1, w_img * h_img), 4),
        "iou_score": seg_info["iou_score"],
        "stability_score": seg_info["stability_score"],
        "prompt_mode": seg_info["prompt_mode"],
        "scope": "2d_mask_only",
        "model_id": "sam2.1_hiera_small",
    })

overlay_path = out_dir / f"sam2_overlay_{spec['run_tag']}.png"
overlay_rgba.convert("RGB").save(overlay_path, "PNG")

print(json.dumps({
    "ok": True,
    "device": device,
    "cuda_peak_mb": cuda_peak_mb,
    "width": w_img,
    "height": h_img,
    "overlay_path": str(overlay_path),
    "segments": out_items,
}))
"""


class SAM2SegmentProvider(SegmentationProvider):
    """Real SAM 2.1 small 2D segmentation provider (isolated CUDA venv safe)."""

    def __init__(
        self,
        *,
        sam2_dir: Path | None = None,
        python_exe: Path | None = None,
    ):
        cfg = get_config()
        self.sam2_dir = (sam2_dir or cfg.sam2_dir).resolve()
        self._explicit_python = python_exe
        self.metadata = ProviderMetadata(
            provider_id="sam2_local",
            display_name="SAM 2.1 Small (Local CUDA PyTorch)",
            runtime="pytorch",
            node_role="secondary",
            capabilities=(ProviderCapability.SEGMENT,),
            vram_req_mb=2200,
            is_paid=False,
            supports_component_decomposition=False,  # Explicit: 2D masks only, never false 3D claims
            supports_auto_rigging=False,
        )
        super().__init__()

    def _python_exe(self) -> Path:
        if self._explicit_python and Path(self._explicit_python).is_file():
            return Path(self._explicit_python)
        cfg = get_config()
        candidates = [
            cfg.worker_venv_dir / "Scripts" / "python.exe",
            cfg.comfyui_dir / ".venv" / "Scripts" / "python.exe",
            Path(sys.executable),
        ]
        for c in candidates:
            if c.is_file():
                return c
        return Path(sys.executable)

    def checkpoint_path(self) -> Path:
        return self.sam2_dir / "sam2.1_hiera_small.pt"

    def config_path(self) -> Path:
        return self.sam2_dir / "sam2.1_hiera_s.yaml"

    def health(self) -> dict[str, Any]:
        ckpt = self.checkpoint_path()
        py = self._python_exe()
        has_sam2 = False
        cuda_ok = False
        if py.is_file():
            try:
                proc = subprocess.run(
                    [str(py), "-c", "import torch, sam2; print(int(torch.cuda.is_available()))"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode == 0:
                    has_sam2 = True
                    cuda_ok = proc.stdout.strip().endswith("1")
            except Exception:
                pass
        return {
            "ok": ckpt.is_file() and has_sam2,
            "checkpoint": str(ckpt),
            "checkpoint_present": ckpt.is_file(),
            "sam2_installed": has_sam2,
            "cuda_available": cuda_ok,
            "python_exe": str(py),
        }

    def segment(
        self,
        req: SegmentationRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        *,
        low_vram: bool = False,
        force_cpu: bool = False,
        max_masks: int = 8,
    ) -> SegmentationResult:
        assert_zero_cost(self.metadata.provider_id, None, zero_cost_mode=ZERO_COST_MODE)
        if not req.image_path.is_file():
            raise FileNotFoundError(f"Segmentation input image not found: {req.image_path}")

        ckpt = self.checkpoint_path()
        if not ckpt.is_file():
            raise RuntimeError(
                f"SAM 2.1 small checkpoint missing at {ckpt}. "
                "Run: python -m visual_engine.models_download --models sam21_small sam21_small_cfg"
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        run_tag = uuid.uuid4().hex[:8]
        spec_file = output_dir / f"sam2_spec_{run_tag}.json"
        spec = {
            "image_path": str(req.image_path.resolve()),
            "output_dir": str(output_dir.resolve()),
            "checkpoint_path": str(ckpt.resolve()),
            "config_path": str(self.config_path().resolve()),
            "points": [list(p) for p in req.points],
            "boxes": [list(b) for b in req.boxes],
            "auto_everything": bool(req.auto_everything),
            "low_vram": bool(low_vram),
            "force_cpu": bool(force_cpu),
            "max_masks": max(1, min(16, int(max_masks))),
            "run_tag": run_tag,
        }
        spec_file.write_text(json.dumps(spec), encoding="utf-8")

        if on_progress:
            on_progress(15.0, "sam2_load", "Loading SAM 2.1 small model")

        try:
            proc = subprocess.run(
                [str(self._python_exe()), "-c", _WORKER_SEGMENT_SCRIPT, str(spec_file)],
                capture_output=True,
                text=True,
                timeout=240,
            )
        finally:
            spec_file.unlink(missing_ok=True)

        if proc.returncode != 0:
            raise RuntimeError(f"SAM 2.1 segmentation failed: {proc.stderr or proc.stdout}")

        payload = None
        for line in reversed((proc.stdout or "").splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    payload = json.loads(line)
                    break
                except Exception:
                    continue
        if not payload or not payload.get("ok"):
            raise RuntimeError(f"Unexpected SAM 2.1 output: {proc.stdout}")

        if on_progress:
            on_progress(90.0, "sam2_packaging", "Collecting 2D masks and cutouts")

        masks: list[AssetArtifact] = []
        cutouts: list[AssetArtifact] = []
        segments_meta: list[dict] = []
        w = int(payload["width"])
        h = int(payload["height"])
        cuda_peak = int(payload.get("cuda_peak_mb", 0))
        device_used = str(payload.get("device") or "cuda")

        for item in payload.get("segments") or []:
            meta = {
                "model_id": "sam2.1_hiera_small",
                "scope": "2d_mask_only",
                "segment_index": item["segment_index"],
                "bbox_xywh": item["bbox_xywh"],
                "area_px": item["area_px"],
                "area_ratio": item["area_ratio"],
                "iou_score": item["iou_score"],
                "stability_score": item["stability_score"],
                "prompt_mode": item["prompt_mode"],
                "device_used": device_used,
                "cuda_peak_mb": cuda_peak,
            }
            segments_meta.append(meta)
            masks.append(
                AssetArtifact(
                    path=Path(item["mask_path"]),
                    mime_type="image/png",
                    width=w,
                    height=h,
                    metadata={**meta, "role": "segment_mask"},
                )
            )
            cutouts.append(
                AssetArtifact(
                    path=Path(item["cutout_path"]),
                    mime_type="image/png",
                    width=w,
                    height=h,
                    metadata={**meta, "role": "segment_cutout"},
                )
            )

        overlay_p = Path(payload["overlay_path"])
        overlay_art = (
            AssetArtifact(
                path=overlay_p,
                mime_type="image/png",
                width=w,
                height=h,
                metadata={
                    "model_id": "sam2.1_hiera_small",
                    "role": "segment_overlay",
                    "scope": "2d_mask_only",
                    "segment_count": len(segments_meta),
                    "device_used": device_used,
                    "cuda_peak_mb": cuda_peak,
                },
            )
            if overlay_p.is_file()
            else None
        )

        if on_progress:
            on_progress(100.0, "completed", f"SAM 2.1 produced {len(segments_meta)} 2D segment(s)")

        return SegmentationResult(
            masks=masks,
            cutouts=cutouts,
            overlay_image=overlay_art,
            segments_meta=segments_meta,
        )
