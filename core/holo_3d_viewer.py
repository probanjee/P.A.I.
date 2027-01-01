"""3D-style Holographic Image Studio & MediaPipe Hand Gesture Controller.

Generates 3D-style holographic images (using Gemini native image models on the
API key or an offline 3D wireframe fallback) into
``C:\\Users\\prosu\\OneDrive\\Desktop\\PaiProjects\\HoloImages``, extrudes any image
into a true interactive 3D heightmap + skeleton wireframe surface, and supports
palm-normalized webcam hand/finger gestures:
  - Pinch distance (thumb tip #4 ↔ index tip #8) / palm_scale  -> Zoom
  - Relative smoothed palm movement                           -> Rotate Yaw & Pitch
  - Finger splay / two-hand spread                            -> Skeleton Brake Separation
"""
from __future__ import annotations

import json
import math
import platform
import re
import struct
import threading
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF, QRadialGradient
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core import artifact_registry
from core.holo_widgets import HoloFloatWidget, _default_palette, _full_pal, _rgba

try:
    import cv2
    _CV2 = True
except Exception:
    _CV2 = False

_BASE_DIR = Path(__file__).resolve().parent.parent
_HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
)
_HAND_MODEL_PATH = _BASE_DIR / "config" / "biometrics" / "hand_landmarker.task"

_HAND_BONES: tuple[tuple[int, int], ...] = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
    (5, 9), (9, 13), (13, 17),
)


def _get_camera_index() -> int:
    try:
        cfg = json.loads((_BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8"))
        return int(cfg.get("camera_index", 0))
    except Exception:
        return 0


def _ensure_hand_model(logger: Callable[[str], None] = print) -> Path:
    _HAND_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    if _HAND_MODEL_PATH.exists() and _HAND_MODEL_PATH.stat().st_size > 200_000:
        return _HAND_MODEL_PATH
    logger("HoloStudio: downloading MediaPipe HandLandmarker model (one-time)...")
    urllib.request.urlretrieve(_HAND_MODEL_URL, str(_HAND_MODEL_PATH))
    return _HAND_MODEL_PATH


def get_visual_workspace_url() -> str:
    """Return local FastAPI Visual Workspace URL (/visual) without exposing credentials."""
    cert = _BASE_DIR / "config" / "certs" / "pai.crt"
    proto = "https" if cert.is_file() else "http"
    return f"{proto}://127.0.0.1:8000/visual"


def _sanitize_slug(prompt: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (prompt or "hologram").strip()).strip("_").lower()
    return s[:36] or "hologram"


def _synthesize_procedural_hologram(prompt: str, out_path: Path) -> Path:
    """Offline procedural 3D shaded hologram fallback."""
    from PIL import Image, ImageDraw, ImageFilter

    W, H = 768, 768
    img = Image.new("RGB", (W, H), (2, 8, 16))
    draw = ImageDraw.Draw(img)
    cx, cy = W // 2, H // 2
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(prompt or "pai")) % 99991
    rng = np.random.default_rng(seed)

    for r in range(60, 360, 36):
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(8, 52, 74), width=1)

    n_sides = int(rng.choice([6, 8, 10, 12]))
    rings = []
    for layer in range(8):
        z_t = (layer - 3.5) / 3.5
        rad = (1.0 - 0.48 * (z_t * z_t)) * rng.uniform(140, 225)
        y_off = int(z_t * 195)
        pts = []
        rot = layer * 0.16
        for i in range(n_sides):
            ang = rot + (2.0 * math.pi * i) / n_sides
            pts.append((cx + int(math.cos(ang) * rad), cy + y_off + int(math.sin(ang) * rad * 0.36)))
        rings.append(pts)

    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    for l_idx, pts in enumerate(rings):
        col = (0, 235, 255) if l_idx % 2 == 0 else (120, 255, 240)
        for i in range(n_sides):
            a, b = pts[i], pts[(i + 1) % n_sides]
            gdraw.line((a, b), fill=col, width=5)
            draw.line((a, b), fill=(225, 252, 255), width=2)
    for l_idx in range(len(rings) - 1):
        for i in range(n_sides):
            gdraw.line((rings[l_idx][i], rings[l_idx + 1][i]), fill=(0, 190, 255), width=3)
            draw.line((rings[l_idx][i], rings[l_idx + 1][i]), fill=(140, 248, 255), width=1)

    for r, col in ((90, (0, 185, 255)), (56, (0, 255, 220)), (28, (240, 255, 255))):
        gdraw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=4)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(225, 255, 255), width=2)

    for _ in range(110):
        px = int(cx + rng.normal(0, 165))
        py = int(cy + rng.normal(0, 165))
        pr = int(rng.integers(1, 4))
        gdraw.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(0, 235, 255))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=6))
    arr = np.clip(np.asarray(img, dtype=np.int16) + np.asarray(glow, dtype=np.int16), 0, 255).astype(np.uint8)
    out = Image.fromarray(arr)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path, "PNG")
    return out_path


def _gemini_blueprint_hologram(prompt: str, out_path: Path) -> bool:
    """When image-gen quota is unavailable, synthesize a recognizable 2.5D vector
    blueprint via ``core.gemini`` (text tier) and shade it into a height-coded PNG."""
    try:
        from PIL import Image, ImageDraw, ImageFilter
        from core import gemini as _gem
    except Exception:
        return False

    spec_prompt = (
        "Design a clean isometric 3D CAD hologram illustration on a 640x640 black canvas.\n"
        f"Subject: {prompt.strip()}\n"
        "Return ONLY valid JSON: {\"shapes\": [ ... ]}, 18 to 40 shapes sorted back-to-front.\n"
        "Each shape is a dict:\n"
        "  {\"kind\": \"poly\"|\"line\"|\"ellipse\", \"depth\": 0.15..1.0,\n"
        "   \"pts\": [[x,y], ...], \"color\": \"cyan\"|\"ice\"|\"gold\"|\"pink\"|\"white\",\n"
        "   \"fill\": true|false, \"width\": 1..4}\n"
        "For \"ellipse\", pts is [[x1,y1],[x2,y2]] bounding box.\n"
        "Center the subject around (320,320) inside x,y in [60..580]. "
        "Higher depth (near 1.0) represents foreground ridges that extrude tallest in 3D."
    )
    resp = _gem.call(spec_prompt, tier=_gem.FAST, timeout_ms=18_000)
    raw = (getattr(resp, "text", None) or "").strip() if resp is not None else ""
    if not raw:
        return False
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return False
    try:
        data = json.loads(m.group(0))
    except Exception:
        return False
    shapes = data.get("shapes")
    if not isinstance(shapes, list) or len(shapes) < 4:
        return False

    W = H = 640
    img = Image.new("RGB", (W, H), (0, 0, 0))
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    gdraw = ImageDraw.Draw(glow)

    pal_map = {
        "cyan": (0, 215, 255),
        "ice": (150, 235, 255),
        "gold": (255, 185, 75),
        "pink": (255, 105, 185),
        "white": (245, 252, 255),
    }

    # Subtle 3D blueprint grid floor
    for k in range(80, 561, 40):
        gdraw.line((k, 90, k, 550), fill=(0, 32, 48), width=1)
        gdraw.line((90, k, 550, k), fill=(0, 32, 48), width=1)

    drawn = 0
    for sh in sorted(shapes, key=lambda s: float(s.get("depth", 0.5)) if isinstance(s, dict) else 0.5):
        if not isinstance(sh, dict):
            continue
        kind = str(sh.get("kind", "poly")).lower()
        pts_raw = sh.get("pts") or []
        pts = [(max(20, min(620, float(p[0]))), max(20, min(620, float(p[1]))))
               for p in pts_raw if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) < 2:
            continue
        depth = max(0.15, min(1.0, float(sh.get("depth", 0.5))))
        base = pal_map.get(str(sh.get("color", "cyan")).lower(), (0, 215, 255))
        # Heightmap intensity scales with depth so Holo3DCanvas extrudes foreground tall
        scale = 0.35 + 0.65 * depth
        col = (int(base[0] * scale), int(base[1] * scale), int(base[2] * scale))
        fill_col = (int(col[0] * 0.68), int(col[1] * 0.68), int(col[2] * 0.68), int(95 + 115 * depth))
        line_col = (min(255, col[0] + 45), min(255, col[1] + 45), min(255, col[2] + 45), 245)
        w = max(1, min(4, int(sh.get("width", 2))))
        do_fill = bool(sh.get("fill", False))

        if kind == "ellipse" and len(pts) >= 2:
            x0, y0 = min(pts[0][0], pts[1][0]), min(pts[0][1], pts[1][1])
            x1, y1 = max(pts[0][0], pts[1][0]), max(pts[0][1], pts[1][1])
            if x1 > x0 and y1 > y0:
                if do_fill:
                    draw.ellipse((x0, y0, x1, y1), fill=fill_col, outline=line_col, width=w)
                else:
                    draw.ellipse((x0, y0, x1, y1), outline=line_col, width=w)
                gdraw.ellipse((x0, y0, x1, y1), outline=col, width=w + 2)
                drawn += 1
        elif kind == "line":
            draw.line(pts, fill=line_col, width=w)
            gdraw.line(pts, fill=col, width=w + 2)
            drawn += 1
        elif len(pts) >= 3:
            if do_fill:
                draw.polygon(pts, fill=fill_col, outline=line_col)
                gdraw.line(pts + [pts[0]], fill=col, width=w + 2)
            else:
                draw.line(pts + [pts[0]], fill=line_col, width=w)
                gdraw.line(pts + [pts[0]], fill=col, width=w + 2)
            drawn += 1

    if drawn < 4:
        return False

    glow = glow.filter(ImageFilter.GaussianBlur(radius=4))
    arr = np.clip(np.asarray(img, dtype=np.int16) + np.asarray(glow, dtype=np.int16), 0, 255).astype(np.uint8)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr).save(out_path, "PNG")
    return True


def generate_holo_image(
    prompt: str,
    api_key: str | None = None,
    *,
    renderer: str = "auto",
    mode: str = "text_to_image",
    source_path: str | Path | None = None,
) -> tuple[Path, str]:
    """Generate an image via local zero-cost ComfyUI/SDXL by default.

    Procedural neon wireframe rendering is strictly opt-in via
    ``renderer='procedural_tech'`` and is no longer used as the default output.
    """
    out_dir = artifact_registry.HOLO_IMAGES_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"{_sanitize_slug(prompt)}_{ts}.png"

    ren = (renderer or "auto").strip().lower()
    if ren in ("procedural", "procedural_tech", "wireframe"):
        _synthesize_procedural_hologram(prompt, out_path)
        resolved = artifact_registry.register_artifact(out_path, kind="holo_image", label=prompt[:60])
        return Path(resolved), "procedural_tech"

    # Default path: local zero-cost ComfyUI/SDXL pipeline (respects user intent)
    from visual_engine.workers.primary_worker import PrimaryImageWorker

    worker = PrimaryImageWorker()
    src = Path(source_path).expanduser().resolve() if source_path else None
    summary = worker.run_sync(
        task_type=mode or "text_to_image",
        prompt=(prompt or "").strip(),
        source_path=src,
    )
    gen_path = Path(summary["storage_uri"])
    out_path.write_bytes(gen_path.read_bytes())
    model_used = str(summary.get("model_id") or "comfyui_sdxl")
    resolved = artifact_registry.register_artifact(out_path, kind="visual_image", label=prompt[:60])
    return Path(resolved), model_used


def _decimate_triangles(tris: np.ndarray, groups: np.ndarray, max_tris: int = 1600) -> tuple[np.ndarray, np.ndarray]:
    if len(tris) <= max_tris:
        return tris, groups
    idx = np.linspace(0, len(tris) - 1, max_tris, dtype=int)
    return tris[idx], groups[idx]


def load_3d_mesh_arrays(path: str | Path, max_tris: int = 1600) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Parse .obj, .stl (ASCII/binary), or .glb in pure Python -> normalized (tris, centroids, group_ids, raw_count)."""
    p = Path(path)
    ext = p.suffix.lower()
    raw_tris: list[np.ndarray] = []
    raw_groups: list[int] = []

    if ext == ".obj":
        verts: list[tuple[float, float, float]] = []
        gid = 0
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith(("o ", "g ")):
                gid += 1
            elif s.startswith("v "):
                parts = s.split()
                if len(parts) >= 4:
                    verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif s.startswith("f "):
                idxs = []
                for tok in s.split()[1:]:
                    vi = int(tok.split("/")[0])
                    idxs.append(vi - 1 if vi > 0 else len(verts) + vi)
                for k in range(1, len(idxs) - 1):
                    v0, v1, v2 = verts[idxs[0]], verts[idxs[k]], verts[idxs[k + 1]]
                    raw_tris.append(np.asarray([v0, v1, v2], dtype=np.float32))
                    raw_groups.append(gid)

    elif ext == ".stl":
        blob = p.read_bytes()
        is_ascii = blob[:6].lower().startswith(b"solid") and b"facet normal" in blob[:2048].lower()
        if is_ascii:
            cur_v: list[tuple[float, float, float]] = []
            for line in blob.decode("utf-8", errors="replace").splitlines():
                ls = line.strip()
                if ls.lower().startswith("vertex "):
                    pts = ls.split()
                    if len(pts) >= 4:
                        cur_v.append((float(pts[1]), float(pts[2]), float(pts[3])))
                        if len(cur_v) == 3:
                            raw_tris.append(np.asarray(cur_v, dtype=np.float32))
                            raw_groups.append(0)
                            cur_v = []
        elif len(blob) >= 84:
            n_tri = struct.unpack_from("<I", blob, 80)[0]
            max_fit = min(n_tri, (len(blob) - 84) // 50)
            for ti in range(max_fit):
                off = 84 + ti * 50 + 12
                coords = struct.unpack_from("<9f", blob, off)
                raw_tris.append(np.asarray([coords[0:3], coords[3:6], coords[6:9]], dtype=np.float32))
                raw_groups.append(0)

    elif ext == ".glb":
        blob = p.read_bytes()
        if len(blob) < 20 or blob[:4] != b"glTF":
            raise ValueError(f"Invalid GLB header: {p}")
        pos = 12
        gltf_json: dict = {}
        bin_chunk = b""
        while pos + 8 <= len(blob):
            c_len, c_type = struct.unpack_from("<II", blob, pos)
            c_data = blob[pos + 8: pos + 8 + c_len]
            if c_type == 0x4E4F534A:
                gltf_json = json.loads(c_data.decode("utf-8", errors="replace"))
            elif c_type == 0x004E4942:
                bin_chunk = c_data
            pos += 8 + c_len

        accessors = gltf_json.get("accessors") or []
        views = gltf_json.get("bufferViews") or []

        def _read_acc(acc_idx: int) -> np.ndarray:
            acc = accessors[acc_idx]
            bv = views[acc["bufferView"]]
            comp = int(acc["componentType"])
            cnt = int(acc["count"])
            atype = str(acc.get("type") or "SCALAR")
            num_comp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[atype]
            dtype_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
            dt = np.dtype(dtype_map[comp]).newbyteorder("<")
            stride = int(bv.get("byteStride") or (dt.itemsize * num_comp))
            base = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
            if stride == dt.itemsize * num_comp:
                arr = np.frombuffer(bin_chunk, dtype=dt, count=cnt * num_comp, offset=base)
                return arr.reshape((cnt, num_comp)) if num_comp > 1 else arr
            out = np.zeros((cnt, num_comp), dtype=dt)
            for idx_r in range(cnt):
                out[idx_r] = np.frombuffer(bin_chunk, dtype=dt, count=num_comp, offset=base + idx_r * stride)
            return out if num_comp > 1 else out.ravel()

        gid = 0
        for mesh in (gltf_json.get("meshes") or []):
            for prim in (mesh.get("primitives") or []):
                attrs = prim.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                pos_arr = _read_acc(int(attrs["POSITION"])).astype(np.float32)
                if "indices" in prim and prim["indices"] is not None:
                    ind = _read_acc(int(prim["indices"])).astype(np.int64).ravel()
                    n_t = len(ind) // 3
                    tris_p = pos_arr[ind[:n_t * 3].reshape((n_t, 3))]
                else:
                    n_t = len(pos_arr) // 3
                    tris_p = pos_arr[:n_t * 3].reshape((n_t, 3, 3))
                if len(tris_p) > 0:
                    raw_tris.append(tris_p)
                    raw_groups.extend([gid] * len(tris_p))
                    gid += 1

    if not raw_tris:
        raise ValueError(f"No 3D triangles parsed from '{p.name}'.")

    tris_np = raw_tris[0] if isinstance(raw_tris[0], np.ndarray) and raw_tris[0].ndim == 3 and len(raw_tris) == 1 else (
        np.concatenate(raw_tris, axis=0) if isinstance(raw_tris[0], np.ndarray) and raw_tris[0].ndim == 3 else np.stack(raw_tris, axis=0)
    )
    groups_np = np.asarray(raw_groups, dtype=np.int32)
    raw_total = int(len(tris_np))
    tris_np, groups_np = _decimate_triangles(tris_np, groups_np, max_tris=max_tris)

    flat = tris_np.reshape((-1, 3))
    b_min = flat.min(axis=0)
    b_max = flat.max(axis=0)
    center = 0.5 * (b_min + b_max)
    span = float(max(1e-5, (b_max - b_min).max()))
    tris_norm = ((tris_np - center) / (0.5 * span)).astype(np.float32)

    group_centers = np.zeros((len(tris_norm), 3), dtype=np.float32)
    for g in np.unique(groups_np):
        mask = groups_np == g
        gc = tris_norm[mask].reshape((-1, 3)).mean(axis=0)
        nrm = float(np.linalg.norm(gc))
        group_centers[mask] = (gc / nrm) if nrm > 1e-4 else np.asarray([0.0, 0.0, 0.0], dtype=np.float32)
    return tris_norm, group_centers, groups_np, raw_total


# ── True Volumetric 3D Extruded Mesh + Skeleton Separation Canvas ────────────

class Holo3DCanvas(QWidget):
    """Renders an image as a true 3D height-displaced volumetric surface + wireframe skeleton."""

    def __init__(self, palette_fn=None, parent=None):
        super().__init__(parent)
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._yaw = -0.35
        self._pitch = 0.22
        self._zoom = 1.0
        self._explode = 0.15
        self._auto_spin = True
        self._drag_last: QPointF | None = None

        # Precomputed 3D mesh grid (28x28 vertices in [-1, 1]^2 x depth), quad colors, skeleton edge lines
        self._mesh_v: np.ndarray | None = None       # (G, G, 3)
        self._mesh_quads: list[tuple[int, int, int, int, QColor]] = []
        self._skel_edges: list[tuple[np.ndarray, np.ndarray]] = []
        self._cloud_pts: np.ndarray | None = None
        self._tri_verts: np.ndarray | None = None     # (N, 3, 3) native 3D GLB/OBJ/STL
        self._tri_offsets: np.ndarray | None = None   # (N, 3) component explode vectors
        self._tri_groups: np.ndarray | None = None
        self._tri_raw_count: int = 0
        self._image_path: Path | None = None
        self._hand_status = ""
        self._hand_pts: list[list[tuple[float, float]]] = []

        self.setMinimumSize(320, 260)
        self.setMouseTracking(True)
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._tick)
        self._tmr.start(35)

    def _tick(self) -> None:
        if self._auto_spin and self._drag_last is None and self.isVisible():
            self._yaw += 0.010
        if self.isVisible():
            self.update()

    def set_transform(self, yaw: float | None = None, pitch: float | None = None,
                      zoom: float | None = None, explode: float | None = None,
                      auto_spin: bool | None = None) -> None:
        if yaw is not None:
            self._yaw = float(yaw)
        if pitch is not None:
            self._pitch = max(-1.15, min(1.15, float(pitch)))
        if zoom is not None:
            self._zoom = max(0.45, min(2.8, float(zoom)))
        if explode is not None:
            self._explode = max(0.0, min(1.0, float(explode)))
        if auto_spin is not None:
            self._auto_spin = bool(auto_spin)
        self.update()

    def reset_view(self) -> None:
        self._yaw, self._pitch, self._zoom, self._explode = -0.35, 0.22, 1.0, 0.15
        self._auto_spin = True
        self.update()

    def set_hand_overlay(self, hands: list[list[tuple[float, float]]], status: str = "") -> None:
        self._hand_pts = hands
        self._hand_status = status
        self.update()

    def load_image(self, path: str | Path) -> bool:
        p = Path(path)
        if not p.exists():
            return False
        img = QImage(str(p))
        if img.isNull():
            return False
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        max_dim = 280
        if max(img.width(), img.height()) > max_dim:
            img = img.scaled(max_dim, max_dim, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        w, h = img.width(), img.height()
        ptr = img.bits()
        ptr.setsize(img.sizeInBytes())
        rgba = np.frombuffer(ptr, dtype=np.uint8).reshape((h, w, 4)).copy()
        rgb = rgba[:, :, :3].astype(np.float32)
        gray = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]) / 255.0

        # Smooth height/depth relief map + edge skeleton extraction
        if _CV2:
            depth = cv2.GaussianBlur(gray.astype(np.float32), (11, 11), 0)
            edges = cv2.Canny((gray * 255).astype(np.uint8), 48, 130).astype(np.float32) / 255.0
            depth = np.clip(0.82 * depth + 0.18 * cv2.GaussianBlur(edges, (5, 5), 0), 0.0, 1.0)
        else:
            depth = gray
            edges = (np.abs(np.diff(gray, axis=1, prepend=gray[:, :1])) +
                     np.abs(np.diff(gray, axis=0, prepend=gray[:1, :])) > 0.16).astype(np.float32)

        # Build true 28x28 3D height-displaced mesh (skips pure black background quads)
        G = 28
        ys = np.linspace(0, h - 1, G).astype(int)
        xs = np.linspace(0, w - 1, G).astype(int)
        verts = np.zeros((G, G, 3), dtype=np.float32)
        for iy, y in enumerate(ys):
            for ix, x in enumerate(xs):
                nx = (x / max(1, w - 1) - 0.5) * 2.0
                ny = (y / max(1, h - 1) - 0.5) * 2.0
                # Radial bulge + intensity height displacement -> real 3D sculptural relief
                rad = math.hypot(nx, ny)
                bulge = max(0.0, 1.0 - rad * 0.65) * 0.28
                nz = (float(depth[y, x]) - 0.22) * 1.15 + bulge
                verts[iy, ix] = (nx, ny, nz)

        self._mesh_v = verts.reshape((-1, 3))
        quads = []
        for iy in range(G - 1):
            for ix in range(G - 1):
                y_mid = (ys[iy] + ys[iy + 1]) // 2
                x_mid = (xs[ix] + xs[ix + 1]) // 2
                lum = float(depth[y_mid, x_mid])
                if lum < 0.05:
                    continue
                rr, gg, bb = rgb[y_mid, x_mid]
                # Blend original color with crisp cyan-blue holographic tint
                c_r = int(max(0, min(255, rr * 0.72 + 12)))
                c_g = int(max(0, min(255, gg * 0.92 + 30)))
                c_b = int(max(0, min(255, bb * 1.02 + 52)))
                al = int(max(85, min(235, 95 + lum * 145)))
                i00 = iy * G + ix
                i01 = iy * G + (ix + 1)
                i11 = (iy + 1) * G + (ix + 1)
                i10 = (iy + 1) * G + ix
                quads.append((i00, i01, i11, i10, QColor(c_r, c_g, c_b, al)))
        self._mesh_quads = quads

        # Build wireframe bone/skeleton ribs along strong structural edges
        skel_edges = []
        for iy in range(G):
            for ix in range(G):
                idx = iy * G + ix
                y, x = ys[iy], xs[ix]
                if float(depth[y, x]) < 0.09 and float(edges[y, x]) < 0.2:
                    continue
                v0 = self._mesh_v[idx]
                if ix + 1 < G and (float(depth[ys[iy], xs[ix + 1]]) >= 0.09):
                    skel_edges.append((v0, self._mesh_v[idx + 1]))
                if iy + 1 < G and (float(depth[ys[iy + 1], xs[ix]]) >= 0.09):
                    skel_edges.append((v0, self._mesh_v[idx + G]))
        self._skel_edges = skel_edges[:700]

        # Dense 3D point cloud for depth sparks
        cy_i, cx_i = np.nonzero(gray > 0.14)
        if cx_i.size > 0:
            step = max(1, cx_i.size // 360)
            xs_c, ys_c = cx_i[::step], cy_i[::step]
            nx = (xs_c / max(1, w - 1) - 0.5) * 2.0
            ny = (ys_c / max(1, h - 1) - 0.5) * 2.0
            nz = (depth[ys_c, xs_c] - 0.25) * 1.4
            self._cloud_pts = np.stack([nx, ny, nz], axis=1).astype(np.float32)
        else:
            self._cloud_pts = None

        self._tri_verts = None
        self._tri_offsets = None
        self._tri_groups = None
        self._tri_raw_count = 0
        self._image_path = p
        self.update()
        return True

    def load_mesh(self, path: str | Path) -> bool:
        """Load real .glb / .obj / .stl geometry directly into the holographic PyQt6 canvas."""
        p = Path(path)
        if not p.is_file():
            return False
        tris, offsets, groups, raw_total = load_3d_mesh_arrays(p)
        self._mesh_v = None
        self._mesh_quads = []
        self._skel_edges = []
        self._cloud_pts = None
        self._tri_verts = tris
        self._tri_offsets = offsets
        self._tri_groups = groups
        self._tri_raw_count = raw_total
        self._image_path = p
        self.update()
        return True

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_last = e.position()
            self._auto_spin = False
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._drag_last is not None:
            d = e.position() - self._drag_last
            self._drag_last = e.position()
            self._yaw += d.x() * 0.012
            self._pitch = max(-1.15, min(1.15, self._pitch + d.y() * 0.012))
            self.update()
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._drag_last = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, _e) -> None:
        self.reset_view()

    def wheelEvent(self, e) -> None:
        delta = e.angleDelta().y() / 120.0
        self._zoom = max(0.45, min(2.8, self._zoom * (1.12 ** delta)))
        self.update()
        e.accept()

    def _project_pt(self, x: float, y: float, z: float, cx: float, cy: float, scale: float):
        cyaw, syaw = math.cos(self._yaw), math.sin(self._yaw)
        cp, sp = math.cos(self._pitch), math.sin(self._pitch)
        x1 = x * cyaw + z * syaw
        z1 = -x * syaw + z * cyaw
        y2 = y * cp - z1 * sp
        z2 = y * sp + z1 * cp
        fov = 4.5
        persp = fov / max(1.2, fov - z2)
        return cx + x1 * scale * persp, cy + y2 * scale * persp, z2, persp

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        W, H = self.width(), self.height()
        cx, cy = W * 0.5, H * 0.5
        scale = min(W, H) * 0.31 * self._zoom

        halo = QRadialGradient(cx, cy + H * 0.16, max(W, H) * 0.58)
        halo.setColorAt(0.0, _rgba(p["PRI"], 46))
        halo.setColorAt(0.6, _rgba(p["DARK"], 155))
        halo.setColorAt(1.0, _rgba("#00040a", 210))
        pt.fillRect(self.rect(), halo)

        # Floor grid
        pt.setPen(QPen(_rgba(p["PRI"], 42), 0.8))
        for g in np.linspace(-1.5, 1.5, 9):
            a = self._project_pt(float(g), 1.15, -1.5, cx, cy, scale)
            b = self._project_pt(float(g), 1.15, 1.5, cx, cy, scale)
            pt.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
            c = self._project_pt(-1.5, 1.15, float(g), cx, cy, scale)
            d = self._project_pt(1.5, 1.15, float(g), cx, cy, scale)
            pt.drawLine(QPointF(c[0], c[1]), QPointF(d[0], d[1]))

        if self._tri_verts is not None:
            sep = self._explode * 0.85
            cyaw, syaw = math.cos(self._yaw), math.sin(self._yaw)
            cp, sp = math.cos(self._pitch), math.sin(self._pitch)
            fov = 4.5
            pts3 = self._tri_verts + (
                (self._tri_offsets[:, None, :] * sep) if self._tri_offsets is not None else 0.0
            )
            x0 = pts3[:, :, 0]
            y0 = -pts3[:, :, 1]  # flip Y so 3D up-axis sits upright on screen
            z0 = pts3[:, :, 2]
            x1 = x0 * cyaw + z0 * syaw
            z1 = -x0 * syaw + z0 * cyaw
            y2 = y0 * cp - z1 * sp
            z2 = y0 * sp + z1 * cp
            persp = fov / np.maximum(1.2, fov - z2)
            sx = cx + x1 * scale * persp
            sy = cy + y2 * scale * persp
            z_avg = z2.mean(axis=1)
            order = np.argsort(z_avg)

            # Face normal brightness along view Z
            e1x = sx[:, 1] - sx[:, 0]
            e1y = sy[:, 1] - sy[:, 0]
            e2x = sx[:, 2] - sx[:, 0]
            e2y = sy[:, 2] - sy[:, 0]
            cross_z = np.abs(e1x * e2y - e1y * e2x)
            norm_scale = float(max(1.0, np.percentile(cross_z, 92))) if len(cross_z) else 1.0

            base_q = QColor(p["PRI"])
            acc_q = QColor(_STARK_GOLD if "_STARK_GOLD" in globals() else "#ffb347")
            edge_pen = QPen(_rgba(p["WHITE"], 105), 0.7)
            pt.setPen(edge_pen)
            for ti in order:
                shade = min(1.0, 0.25 + 0.75 * (float(cross_z[ti]) / norm_scale))
                g_idx = int(self._tri_groups[ti]) if self._tri_groups is not None else 0
                c_src = acc_q if (g_idx % 2 == 1) else base_q
                fill = QColor(
                    int(c_src.red() * shade),
                    int(c_src.green() * shade),
                    int(c_src.blue() * shade),
                    int(95 + 115 * shade),
                )
                pt.setBrush(fill)
                poly = QPolygonF([
                    QPointF(float(sx[ti, 0]), float(sy[ti, 0])),
                    QPointF(float(sx[ti, 1]), float(sy[ti, 1])),
                    QPointF(float(sx[ti, 2]), float(sy[ti, 2])),
                ])
                pt.drawPolygon(poly)

            if self._hand_pts:
                ox, oy, ow, oh = W - 110, 10, 98, 72
                pt.setBrush(_rgba(p["DARK"], 180))
                pt.setPen(QPen(_rgba(p["GREEN"], 200), 1.0))
                pt.drawRoundedRect(QRectF(ox, oy, ow, oh), 4, 4)
            pt.setPen(_rgba(p["TEXT_MED"], 220))
            pt.setFont(QFont("Consolas", 7))
            st = f"3D MESH ({self._tri_raw_count} TRIS) | YAW {math.degrees(self._yaw) % 360:5.1f}°  ZOOM {self._zoom:.2f}x  SEP {self._explode:.0%}"
            if self._hand_status:
                st += f"  |  {self._hand_status}"
            pt.drawText(QRectF(8, H - 18, W - 16, 16), Qt.AlignmentFlag.AlignLeft, st)
            return

        if self._mesh_v is None or not self._mesh_quads:
            pt.setPen(_rgba(p["PRI"], 190))
            pt.setFont(QFont("Bahnschrift", 9, QFont.Weight.Bold))
            pt.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                        "Enter a prompt and run Visual Engine\nor OPEN a 2D image / .glb / .obj / .stl mesh")
            return

        sep = self._explode * 0.95
        # Bounding hologram box
        bz = 0.45 + sep
        corners = [(-1.02, -1.02, -bz), (1.02, -1.02, -bz), (1.02, 1.02, -bz), (-1.02, 1.02, -bz),
                   (-1.02, -1.02, bz), (1.02, -1.02, bz), (1.02, 1.02, bz), (-1.02, 1.02, bz)]
        pc = [self._project_pt(*c, cx, cy, scale) for c in corners]
        pt.setPen(QPen(_rgba(p["PRI"], 75), 0.9, Qt.PenStyle.DashLine))
        for i, j in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)):
            pt.drawLine(QPointF(pc[i][0], pc[i][1]), QPointF(pc[j][0], pc[j][1]))

        # Layer 1: Rear wireframe shell pulled back during skeleton brake separation
        if sep > 0.08 and self._skel_edges:
            pt.setPen(QPen(_rgba(p["PRI"], int(60 + 90 * self._explode)), 0.7))
            for a, b in self._skel_edges[::2]:
                pa = self._project_pt(float(a[0]), float(a[1]), float(a[2]) - sep * 0.85, cx, cy, scale)
                pb = self._project_pt(float(b[0]), float(b[1]), float(b[2]) - sep * 0.85, cx, cy, scale)
                pt.drawLine(QPointF(pa[0], pa[1]), QPointF(pb[0], pb[1]))

        # Layer 2: Volumetric 3D shaded height-displaced quads (painter's sort back->front)
        projected_verts = [
            self._project_pt(float(vx), float(vy), float(vz), cx, cy, scale)
            for vx, vy, vz in self._mesh_v
        ]
        draw_q = []
        for i0, i1, i2, i3, col in self._mesh_quads:
            v0, v1, v2, v3 = projected_verts[i0], projected_verts[i1], projected_verts[i2], projected_verts[i3]
            z_avg = (v0[2] + v1[2] + v2[2] + v3[2]) * 0.25
            poly = QPolygonF([QPointF(v0[0], v0[1]), QPointF(v1[0], v1[1]),
                              QPointF(v2[0], v2[1]), QPointF(v3[0], v3[1])])
            draw_q.append((z_avg, poly, col))
        draw_q.sort(key=lambda item: item[0])

        pt.setPen(QPen(_rgba(p["PRI"], 45), 0.5))
        for _zavg, poly, col in draw_q:
            pt.setBrush(col)
            pt.drawPolygon(poly)

        # Layer 3: Front glowing skeleton wireframe pulled forward along +Z on brake separation
        skel_z_off = sep * 0.92
        pt.setPen(QPen(_rgba(p["WHITE"], int(95 + 135 * self._explode)), 0.95))
        for a, b in self._skel_edges:
            pa = self._project_pt(float(a[0]), float(a[1]), float(a[2]) + skel_z_off, cx, cy, scale)
            pb = self._project_pt(float(b[0]), float(b[1]), float(b[2]) + skel_z_off, cx, cy, scale)
            pt.drawLine(QPointF(pa[0], pa[1]), QPointF(pb[0], pb[1]))

        # Layer 4: Brake separation Z-axis tether rays between surface & exploded skeleton
        if sep > 0.08 and self._skel_edges:
            pt.setPen(QPen(_rgba("#ffb347", int(60 + 130 * self._explode)), 0.8))
            step = max(1, len(self._skel_edges) // 36)
            for idx in range(0, len(self._skel_edges), step):
                a, _b = self._skel_edges[idx]
                p0 = self._project_pt(float(a[0]), float(a[1]), float(a[2]) - sep * 0.85, cx, cy, scale)
                p1 = self._project_pt(float(a[0]), float(a[1]), float(a[2]) + skel_z_off, cx, cy, scale)
                pt.drawLine(QPointF(p0[0], p0[1]), QPointF(p1[0], p1[1]))

        # Layer 5: Floating 3D point cloud
        if self._cloud_pts is not None:
            spread = 1.0 + self._explode * 1.4
            pt.setPen(Qt.PenStyle.NoPen)
            for px, py, pz in self._cloud_pts:
                sx, sy, sz, _per = self._project_pt(float(px), float(py), float(pz) * spread, cx, cy, scale)
                al = int(max(50, min(230, 125 + sz * 70)))
                pt.setBrush(_rgba(p["WHITE"] if sz > 0.35 else p["PRI"], al))
                pt.drawEllipse(QPointF(sx, sy), 1.4, 1.4)

        # Mini live hand skeleton HUD overlay (top-right corner)
        if self._hand_pts:
            ox, oy, ow, oh = W - 110, 10, 98, 72
            pt.setBrush(_rgba(p["DARK"], 180))
            pt.setPen(QPen(_rgba(p["GREEN"], 200), 1.0))
            pt.drawRoundedRect(QRectF(ox, oy, ow, oh), 4, 4)
            pt.setPen(QPen(_rgba(p["GREEN"], 180), 1.1))
            for hpts in self._hand_pts:
                for i0, i1 in _HAND_BONES:
                    if i0 < len(hpts) and i1 < len(hpts):
                        pt.drawLine(
                            QPointF(ox + (1.0 - hpts[i0][0]) * ow, oy + hpts[i0][1] * oh),
                            QPointF(ox + (1.0 - hpts[i1][0]) * ow, oy + hpts[i1][1] * oh),
                        )
                pt.setBrush(QColor("#ffb347"))
                pt.setPen(Qt.PenStyle.NoPen)
                for hx, hy in hpts:
                    pt.drawEllipse(QPointF(ox + (1.0 - hx) * ow, oy + hy * oh), 1.8, 1.8)

        pt.setPen(_rgba(p["TEXT_MED"], 220))
        pt.setFont(QFont("Consolas", 7))
        st = f"YAW {math.degrees(self._yaw) % 360:5.1f}°  PITCH {math.degrees(self._pitch):+4.1f}°  ZOOM {self._zoom:.2f}x  SKELETON {self._explode:.0%}"
        if self._hand_status:
            st += f"  |  {self._hand_status}"
        pt.drawText(QRectF(8, H - 18, W - 16, 16), Qt.AlignmentFlag.AlignLeft, st)


# ── Floating Holographic 3D Studio Window ────────────────────────────────────

class HoloImageStudioWidget(HoloFloatWidget):
    """Floating 3D Image Generator + True 3D Viewer + Palm-Normalized Webcam Hand Gestures."""

    _gesture_sig = pyqtSignal(dict)
    _gen_done_sig = pyqtSignal(str, str)

    def __init__(self, palette_fn=None, parent=None, logger_cb=None):
        super().__init__("3D HOLO STUDIO", palette_fn=palette_fn, parent=parent,
                         resizable=True, code_tag="HOLO.3D")
        self._min_resize = QSize(430, 380)
        self._logger_cb = logger_cb or (lambda _m: None)
        self._gesture_stop = threading.Event()
        self._gesture_running = False
        self._current_path: Path | None = None
        self.resize(580, 490)

        self._gesture_sig.connect(self._on_gesture_data)
        self._gen_done_sig.connect(self._on_gen_done)

        bl = self.body_layout()
        top = QHBoxLayout()
        top.setSpacing(5)
        self._prompt_in = QLineEdit()
        self._prompt_in.setPlaceholderText("Describe a 3D hologram (e.g. Iron Man Mark 85 helmet)…")
        self._prompt_in.setFixedHeight(26)
        self._prompt_in.setFont(QFont("Bahnschrift", 8))
        self._prompt_in.setStyleSheet(
            "QLineEdit { background: rgba(0, 18, 28, 175); color: #e8f8ff; "
            "border: 1px solid #008fb8; border-radius: 2px; padding: 0 7px; }"
        )
        self._prompt_in.returnPressed.connect(lambda: self.generate_async(self._prompt_in.text()))
        top.addWidget(self._prompt_in, 1)

        def _btn(txt: str) -> QPushButton:
            b = QPushButton(txt)
            b.setFixedHeight(26)
            b.setFont(QFont("Bahnschrift", 7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(0, 34, 50, 175); color: #d4f2ff; "
                "border: 1px solid #009dc8; border-radius: 2px; padding: 0 8px; }"
                "QPushButton:hover { border-color: #ffb347; color: #ffb347; }"
            )
            return b

        self._op_combo = QComboBox()
        self._op_combo.setFixedHeight(26)
        self._op_combo.setFont(QFont("Bahnschrift", 7, QFont.Weight.Bold))
        self._op_combo.setStyleSheet(
            "QComboBox { background: rgba(0, 22, 34, 185); color: #d4f2ff; "
            "border: 1px solid #009dc8; border-radius: 2px; padding: 0 6px; }"
        )
        for label, mode_key in (
            ("SDXL Generate", "text_to_image"),
            ("Img2Img Edit", "image_to_image"),
            ("BG Remove", "bg_remove"),
            ("Upscale 4x", "upscale"),
            ("Segment SAM2", "segment"),
            ("Analyze Qwen-VL", "understand"),
            ("2D -> 3D GLB", "reconstruct_3d"),
            ("Procedural Tech", "procedural_tech"),
        ):
            self._op_combo.addItem(label, mode_key)
        top.addWidget(self._op_combo)

        self._gen_btn = _btn("EXECUTE")
        self._gen_btn.clicked.connect(lambda: self.generate_async(self._prompt_in.text()))
        top.addWidget(self._gen_btn)

        open_btn = _btn("OPEN")
        open_btn.clicked.connect(self._browse_image)
        top.addWidget(open_btn)
        bl.addLayout(top)

        self.canvas = Holo3DCanvas(palette_fn=palette_fn, parent=self)
        bl.addWidget(self.canvas, 1)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        sep_lbl = QLabel("EXPLODE / SEP")
        sep_lbl.setFont(QFont("Consolas", 6, QFont.Weight.Bold))
        sep_lbl.setStyleSheet("color: #7ac8e0; background: transparent;")
        ctrl.addWidget(sep_lbl)

        self._explode_sl = QSlider(Qt.Orientation.Horizontal)
        self._explode_sl.setRange(0, 100)
        self._explode_sl.setValue(15)
        self._explode_sl.setFixedWidth(100)
        self._explode_sl.valueChanged.connect(lambda v: self.canvas.set_transform(explode=v / 100.0))
        ctrl.addWidget(self._explode_sl)

        self._gest_btn = _btn("HAND GESTURES: OFF")
        self._gest_btn.clicked.connect(self.toggle_gestures)
        ctrl.addWidget(self._gest_btn)

        rst_btn = _btn("RESET")
        rst_btn.clicked.connect(lambda: (self.canvas.reset_view(), self._explode_sl.setValue(15)))
        ctrl.addWidget(rst_btn)

        rev_btn = _btn("EXPLORER")
        rev_btn.clicked.connect(self._reveal_current)
        ctrl.addWidget(rev_btn)
        bl.addLayout(ctrl)

        self._status_lbl = QLabel("Native Holo 3D Studio (Images + .GLB/.OBJ/.STL) · Drag rotates · Scroll zooms.")
        self._status_lbl.setFont(QFont("Consolas", 7))
        self._status_lbl.setStyleSheet("color: #6ab8d4; background: transparent;")
        bl.addWidget(self._status_lbl)
        self.hide()

    def generate_async(self, prompt: str) -> None:
        op_mode = str(self._op_combo.currentData() or "text_to_image")
        p = (prompt or "cybernetic reactor core").strip()
        src = self._current_path if (self._current_path and self._current_path.is_file()) else None
        if op_mode in ("image_to_image", "bg_remove", "upscale", "segment", "understand", "reconstruct_3d") and src is None:
            self._status_lbl.setText(f"Select or generate a source image via OPEN before running '{op_mode}'.")
            return
        self._gen_btn.setEnabled(False)
        self._status_lbl.setText(f"Running native Visual Engine [{op_mode}] for '{p[:34]}'…")
        self.show()
        self.raise_()

        def work():
            try:
                if op_mode in ("text_to_image", "image_to_image", "bg_remove", "upscale", "procedural_tech"):
                    ren = "procedural_tech" if op_mode == "procedural_tech" else "auto"
                    out_path, mode = generate_holo_image(
                        p, renderer=ren, mode=op_mode, source_path=src,
                    )
                    self._gen_done_sig.emit(str(out_path), mode)
                    return

                from visual_engine.workers.primary_worker import PrimaryImageWorker
                worker = PrimaryImageWorker(allow_local_vision_fallback=True)
                summary = worker.run_sync(task_type=op_mode, prompt=p, source_path=src)
                uri = str(summary.get("storage_uri") or "")
                note = str(summary.get("summary") or summary.get("model_id") or op_mode)
                self._gen_done_sig.emit(uri or str(src or ""), note)
            except Exception as e:
                self._gen_done_sig.emit("", f"error:{e}")

        threading.Thread(target=work, daemon=True, name="holo-gen").start()

    def _on_gen_done(self, path_str: str, mode: str) -> None:
        self._gen_btn.setEnabled(True)
        if not path_str:
            self._status_lbl.setText(f"Visual operation failed: {mode}")
            return
        self.open_image(path_str)
        src_note = "Procedural Technical Renderer" if mode == "procedural_tech" else mode
        self._status_lbl.setText(f"Ready ({src_note}): {Path(path_str).name}")
        self._logger_cb(f"SYS: Visual output ready at {path_str} ({src_note}).")

    def open_image(self, path_str: str) -> bool:
        p = Path(path_str)
        ext = p.suffix.lower()
        ok = self.canvas.load_mesh(p) if ext in (".glb", ".obj", ".stl") else self.canvas.load_image(p)
        if ok:
            self._current_path = p
            kind = "3D Mesh" if ext in (".glb", ".obj", ".stl") else "Hologram Relief"
            self._status_lbl.setText(f"Loaded {kind}: {p.name}")
            self.show()
            self.raise_()
            return True
        self._status_lbl.setText(f"Could not load asset: {path_str}")
        return False

    def _browse_image(self) -> None:
        start = str(artifact_registry.HOLO_IMAGES_DIR if artifact_registry.HOLO_IMAGES_DIR.exists()
                    else artifact_registry.DEFAULT_PROJECTS_ROOT)
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Hologram Image or 3D Mesh", start,
            "Visual & 3D Assets (*.png *.jpg *.jpeg *.webp *.bmp *.glb *.obj *.stl)"
        )
        if path:
            self.open_image(path)

    def _reveal_current(self) -> None:
        target = str(self._current_path) if self._current_path else str(artifact_registry.HOLO_IMAGES_DIR)
        ok, msg = artifact_registry.open_in_explorer(target)
        self._status_lbl.setText(msg)
        self._logger_cb(f"SYS: {msg}" if ok else f"ERR: {msg}")

    def toggle_gestures(self) -> None:
        self.set_gestures(not self._gesture_running)

    def set_gestures(self, enable: bool) -> None:
        if enable and not self._gesture_running:
            self._gesture_stop.clear()
            self._gesture_running = True
            self._gest_btn.setText("HAND GESTURES: ON")
            self._status_lbl.setText("Opening camera for MediaPipe hand gesture control…")
            threading.Thread(target=self._gesture_loop, daemon=True, name="holo-gestures").start()
        elif not enable and self._gesture_running:
            self._gesture_stop.set()
            self._gesture_running = False
            self._gest_btn.setText("HAND GESTURES: OFF")
            self.canvas.set_hand_overlay([], "")

    def _gesture_loop(self) -> None:
        if not _CV2:
            self._gesture_sig.emit({"error": "OpenCV unavailable"})
            return
        cap = None
        landmarker = None
        try:
            import mediapipe as mp
            model_path = _ensure_hand_model(self._logger_cb)
            opts = mp.tasks.vision.HandLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
                running_mode=mp.tasks.vision.RunningMode.IMAGE,
                num_hands=2,
                min_hand_detection_confidence=0.45,
                min_hand_presence_confidence=0.45,
                min_tracking_confidence=0.45,
            )
            landmarker = mp.tasks.vision.HandLandmarker.create_from_options(opts)
            backend = cv2.CAP_DSHOW if platform.system() == "Windows" else cv2.CAP_ANY
            pref = _get_camera_index()
            for idx in dict.fromkeys([pref, 0, 1]):
                c = cv2.VideoCapture(idx, backend)
                if not c.isOpened():
                    c = cv2.VideoCapture(idx)
                if c.isOpened():
                    cap = c
                    break
            if cap is None:
                self._gesture_sig.emit({"error": "Camera could not be opened"})
                return

            for _ in range(4):
                cap.read()

            # EMA state & neutral palm calibration
            s_yaw, s_pitch, s_zoom, s_sep = self.canvas._yaw, self.canvas._pitch, self.canvas._zoom, self.canvas._explode
            anchor_xy = None
            alpha = 0.34

            while not self._gesture_stop.wait(0.035) and cap.isOpened():
                ret, frame = cap.read()
                if not ret or frame is None:
                    continue
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                hands_out = []
                if res.hand_landmarks:
                    for hlm in res.hand_landmarks:
                        hands_out.append([(float(l.x), float(l.y)) for l in hlm])
                    h0 = res.hand_landmarks[0]
                    palm_x, palm_y = float(h0[9].x), float(h0[9].y)
                    if anchor_xy is None:
                        anchor_xy = (palm_x, palm_y)

                    # Palm size (wrist #0 <-> middle MCP #9) makes pinch & splay distance-invariant
                    palm_scale = max(0.05, math.hypot(float(h0[9].x - h0[0].x), float(h0[9].y - h0[0].y)))

                    # Mirrored webcam delta -> smooth continuous yaw / pitch
                    t_yaw = (anchor_xy[0] - palm_x) * 5.2
                    t_pitch = max(-1.05, min(1.05, (palm_y - anchor_xy[1]) * 3.2))

                    # Normalized thumb-index pinch -> Zoom
                    pinch_ratio = math.hypot(float(h0[4].x - h0[8].x), float(h0[4].y - h0[8].y)) / palm_scale
                    t_zoom = max(0.55, min(2.5, 0.45 + pinch_ratio * 1.15))

                    # Two-hand spread OR normalized 5-finger splay -> Skeleton Brake Separation
                    if len(res.hand_landmarks) >= 2:
                        h1 = res.hand_landmarks[1]
                        spread = math.hypot(float(h0[9].x - h1[9].x), float(h0[9].y - h1[9].y))
                        t_sep = max(0.0, min(1.0, (spread - 0.14) * 2.2))
                    else:
                        tips = [h0[i] for i in (4, 8, 12, 16, 20)]
                        splay = (sum(math.hypot(float(t.x - h0[0].x), float(t.y - h0[0].y)) for t in tips) / 5.0) / palm_scale
                        t_sep = max(0.0, min(1.0, (splay - 1.15) * 1.45))

                    s_yaw = (1.0 - alpha) * s_yaw + alpha * t_yaw
                    s_pitch = (1.0 - alpha) * s_pitch + alpha * t_pitch
                    s_zoom = (1.0 - alpha) * s_zoom + alpha * t_zoom
                    s_sep = (1.0 - alpha) * s_sep + alpha * t_sep

                    self._gesture_sig.emit({
                        "yaw": s_yaw, "pitch": s_pitch, "zoom": s_zoom, "explode": s_sep,
                        "hands": hands_out,
                        "status": f"TRACKING {len(hands_out)} HAND · PINCH=ZOOM · SPLAY=SEP",
                    })
                else:
                    anchor_xy = None
                    self._gesture_sig.emit({"hands": [], "status": "Show hand to webcam…"})
        except Exception as e:
            self._gesture_sig.emit({"error": str(e)})
        finally:
            if landmarker is not None:
                try:
                    landmarker.close()
                except Exception:
                    pass
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            self._gesture_running = False

    def _on_gesture_data(self, data: dict) -> None:
        if "error" in data:
            self._gesture_running = False
            self._gest_btn.setText("HAND GESTURES: OFF")
            msg = f"Hand gesture error: {data['error']}"
            self._status_lbl.setText(msg)
            self._logger_cb(f"ERR: {msg}")
            self.canvas.set_hand_overlay([], "")
            return
        if "yaw" in data:
            self.canvas.set_transform(
                yaw=data["yaw"], pitch=data["pitch"], zoom=data["zoom"],
                explode=data["explode"], auto_spin=False,
            )
            self._explode_sl.blockSignals(True)
            self._explode_sl.setValue(int(data["explode"] * 100))
            self._explode_sl.blockSignals(False)
        self.canvas.set_hand_overlay(data.get("hands") or [], data.get("status") or "")

    def hideEvent(self, e) -> None:
        self.set_gestures(False)
        super().hideEvent(e)
