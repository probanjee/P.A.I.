"""Environmental CV pipeline composing OpenCV metrics, Qwen2.5-VL 3B, and SAM 2.1 small."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_bgr(image_path: Path) -> np.ndarray:
    arr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if arr is None:
        raise ValueError(f"Unable to decode image file: {image_path}")
    return arr


class SpatialAwarenessEngine:
    """Extracts grounded environmental vision telemetry (OpenCV + optional Qwen2.5-VL / SAM 2.1)."""

    def __init__(self, *, ollama_url: str | None = None):
        self.ollama_url = ollama_url
        self._lock = threading.RLock()
        self._last_gray_by_source: dict[str, np.ndarray] = {}

    def inspect_frame(
        self,
        image_path: Path,
        *,
        source: str = "camera",
        prev_image_path: Path | None = None,
        use_vlm: bool = False,
        use_sam2: bool = False,
        question: str = "Identify visible objects, workspace hazards, and physical layout accurately.",
        output_dir: Path | None = None,
        max_regions: int = 8,
    ) -> dict[str, Any]:
        """Analyze a frame with CPU OpenCV and optional GPU-guarded Qwen2.5-VL / SAM 2.1."""
        path = Path(image_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Frame not found: {path}")

        bgr = _load_bgr(path)
        h, w = int(bgr.shape[0]), int(bgr.shape[1])
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        mean_luma = round(float(gray.mean()), 2)

        edges = cv2.Canny(gray, 60, 180)
        edge_density = round(float(np.count_nonzero(edges)) / max(1, edges.size), 4)

        # Threshold gradient contours to isolate salient foreground shapes without fabrication
        _, bin_img = cv2.threshold(edges, 127, 255, cv2.THRESH_BINARY)
        kernel = np.ones((5, 5), dtype=np.uint8)
        closed = cv2.morphologyEx(bin_img, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_area = max(32.0, 0.0008 * float(w * h))
        regions: list[dict[str, Any]] = []
        for cnt in sorted(contours, key=cv2.contourArea, reverse=True):
            area = float(cv2.contourArea(cnt))
            if area < min_area:
                continue
            rx, ry, rw, rh = cv2.boundingRect(cnt)
            regions.append({
                "bbox_xywh": [int(rx), int(ry), int(rw), int(rh)],
                "area_px": int(area),
                "area_ratio": round(area / max(1, w * h), 4),
            })
            if len(regions) >= max(1, int(max_regions)):
                break

        # Frame-to-frame OpenCV motion ratio (explicit baseline or cached previous frame)
        motion_score: float | None = None
        motion_centroid: list[int] | None = None
        prev_gray: np.ndarray | None = None
        if prev_image_path is not None:
            prev_bgr = _load_bgr(Path(prev_image_path).resolve())
            prev_gray = cv2.cvtColor(prev_bgr, cv2.COLOR_BGR2GRAY)
            if prev_gray.shape != gray.shape:
                prev_gray = cv2.resize(prev_gray, (w, h), interpolation=cv2.INTER_AREA)
        else:
            with self._lock:
                cached = self._last_gray_by_source.get(source)
                if cached is not None and cached.shape == gray.shape:
                    prev_gray = cached
                self._last_gray_by_source[source] = gray.copy()

        if prev_gray is not None:
            diff = cv2.absdiff(gray, prev_gray)
            active_mask = diff > 20
            changed = int(np.count_nonzero(active_mask))
            motion_score = round(float(changed) / max(1, gray.size), 4)
            if changed > 0:
                ys, xs = np.nonzero(active_mask)
                motion_centroid = [int(xs.mean()), int(ys.mean())]

        warnings: list[str] = []
        annotated_path: str | None = None
        if output_dir is not None:
            out_dir = Path(output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            vis = bgr.copy()
            for r in regions:
                rx, ry, rw, rh = r["bbox_xywh"]
                cv2.rectangle(vis, (rx, ry), (rx + rw, ry + rh), (0, 220, 120), 2)
            out_file = out_dir / f"env_annotated_{uuid.uuid4().hex[:8]}.png"
            cv2.imwrite(str(out_file), vis)
            annotated_path = str(out_file)

        vlm_summary = ""
        vlm_objects: list[str] = []
        vlm_model: str | None = None
        if use_vlm:
            try:
                from visual_engine.providers.base import VisionUnderstandingRequest
                from visual_engine.providers.vision_qwen import QwenVLUnderstandProvider

                prov = QwenVLUnderstandProvider(ollama_url=self.ollama_url)
                res = prov.analyze(VisionUnderstandingRequest(image_path=path, question=question))
                vlm_summary = res.summary
                vlm_objects = list(res.objects or [])
                vlm_model = str((res.raw_response or {}).get("model_id") or "qwen2.5vl:3b")
            except Exception as exc:
                warnings.append(f"VLM_UNAVAILABLE: {exc}")

        sam2_segments: list[dict[str, Any]] = []
        if use_sam2:
            try:
                from visual_engine.hardware import get_gpu_manager
                from visual_engine.providers.base import SegmentationRequest
                from visual_engine.providers.sam2 import SAM2SegmentationProvider

                sam_prov = SAM2SegmentationProvider()
                gpu_mgr = get_gpu_manager()
                with gpu_mgr.acquire("phase_c4_sam2", vram_req_mb=1800, timeout_s=5.0):
                    sam_out = (output_dir or path.parent) / f"c4_sam2_{uuid.uuid4().hex[:6]}"
                    sres = sam_prov.segment(
                        SegmentationRequest(image_path=path, auto_everything=True),
                        output_dir=sam_out,
                        max_masks=6,
                    )
                    sam2_segments = list(sres.segments_meta or [])
            except Exception as exc:
                warnings.append(f"SAM2_UNAVAILABLE: {exc}")

        summary_parts = [
            f"Frame {w}x{h} (luma={mean_luma:.1f}, edges={edge_density:.4f}, regions={len(regions)})"
        ]
        if motion_score is not None:
            summary_parts.append(f"motion_ratio={motion_score:.4f}")
        if vlm_summary:
            summary_parts.append(f"VLM: {vlm_summary[:240]}")

        return {
            "id": str(uuid.uuid4()),
            "ts": _utcnow_iso(),
            "source": source,
            "image_path": str(path),
            "width": w,
            "height": h,
            "mean_luma": mean_luma,
            "edge_density": edge_density,
            "motion_score": motion_score,
            "motion_centroid": motion_centroid,
            "region_count": len(regions),
            "regions": regions,
            "annotated_path": annotated_path,
            "vlm_model": vlm_model,
            "vlm_summary": vlm_summary,
            "objects": vlm_objects,
            "sam2_segments": sam2_segments,
            "warnings": warnings,
            "summary": " | ".join(summary_parts),
        }
