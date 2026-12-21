"""3D-style Holographic Image Studio & MediaPipe Hand Gesture Controller.

Turns any prompt (via Imagen / Gemini or procedural holographic fallback) or
existing image file into an interactive multi-layer 3D holographic scene with:
  - Perspective 3D rotation (yaw / pitch)
  - Zoom
  - Skeleton brake separation (exploded Z-axis layers + wireframe ribs + depth rays)
  - Optional webcam hand/finger gestures via MediaPipe HandLandmarker:
      * Pinch distance (thumb tip #4 ↔ index tip #8)  -> Zoom
      * Palm center movement                          -> Rotate (yaw / pitch)
      * Finger splay OR two-hand spread               -> Skeleton brake separation

Generated images are stored under
``C:\\Users\\prosu\\OneDrive\\Desktop\\PaiProjects\\HoloImages`` and registered
in ``core.artifact_registry`` so PAI always knows the exact verified path.
"""
from __future__ import annotations

import math
import os
import platform
import re
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap, QRadialGradient
from PyQt6.QtWidgets import (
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

_HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
)
_HAND_MODEL_PATH = Path(__file__).resolve().parent.parent / "config" / "biometrics" / "hand_landmarker.task"


def _ensure_hand_model(logger: Callable[[str], None] = print) -> Path:
    _HAND_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    if _HAND_MODEL_PATH.exists() and _HAND_MODEL_PATH.stat().st_size > 200_000:
        return _HAND_MODEL_PATH
    logger("HoloStudio: downloading MediaPipe HandLandmarker model (one-time)...")
    urllib.request.urlretrieve(_HAND_MODEL_URL, str(_HAND_MODEL_PATH))
    return _HAND_MODEL_PATH


def _sanitize_slug(prompt: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (prompt or "hologram").strip()).strip("_").lower()
    return (s[:36] or "hologram")


def _synthesize_procedural_hologram(prompt: str, out_path: Path) -> Path:
    """Create a crisp glowing 3D-style blueprint/hologram PNG when Imagen is unavailable."""
    from PIL import Image, ImageDraw, ImageFilter

    W, H = 768, 768
    img = Image.new("RGB", (W, H), (2, 8, 16))
    draw = ImageDraw.Draw(img)
    cx, cy = W // 2, H // 2

    # Deterministic seed from prompt so different prompts generate distinct 3D geometry
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(prompt or "pai")) % 99991
    rng = np.random.default_rng(seed)

    # Radial grid backdrop
    for r in range(60, 360, 36):
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(8, 52, 74), width=1)
    for a in range(0, 360, 15):
        ar = math.radians(a)
        draw.line(
            (cx + int(math.cos(ar) * 40), cy + int(math.sin(ar) * 40),
             cx + int(math.cos(ar) * 350), cy + int(math.sin(ar) * 350)),
            fill=(6, 40, 58), width=1,
        )

    # 3D wireframe polyhedron / mech silhouette depending on prompt hash
    n_sides = int(rng.choice([5, 6, 8, 10, 12]))
    rings = []
    for layer in range(7):
        z_t = (layer - 3) / 3.0
        rad = (1.0 - 0.55 * (z_t * z_t)) * rng.uniform(135, 225)
        y_off = int(z_t * 190)
        pts = []
        rot = layer * 0.14
        for i in range(n_sides):
            ang = rot + (2.0 * math.pi * i) / n_sides
            px = cx + int(math.cos(ang) * rad)
            py = cy + y_off + int(math.sin(ang) * rad * 0.34)
            pts.append((px, py))
        rings.append(pts)

    # Draw structural ribs (vertical skeleton)
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    for l_idx, pts in enumerate(rings):
        col = (0, 220, 255) if l_idx % 2 == 0 else (110, 255, 240)
        for i in range(n_sides):
            a, b = pts[i], pts[(i + 1) % n_sides]
            gdraw.line((a, b), fill=col, width=4)
            draw.line((a, b), fill=(210, 252, 255), width=2)
    for l_idx in range(len(rings) - 1):
        for i in range(n_sides):
            gdraw.line((rings[l_idx][i], rings[l_idx + 1][i]), fill=(0, 180, 255), width=3)
            draw.line((rings[l_idx][i], rings[l_idx + 1][i]), fill=(120, 245, 255), width=1)

    # Inner glowing core sphere
    for r, col in ((82, (0, 175, 255)), (52, (0, 255, 220)), (26, (235, 255, 255))):
        gdraw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=4)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(220, 255, 255), width=2)

    # Accent particles
    for _ in range(95):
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


def generate_holo_image(prompt: str, api_key: str | None = None) -> tuple[Path, str]:
    """Generate a 3D-style hologram image into PaiProjects\\HoloImages and register it."""
    out_dir = artifact_registry.HOLO_IMAGES_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"{_sanitize_slug(prompt)}_{ts}.png"

    styled_prompt = (
        f"3D futuristic cyan holographic blueprint render of {prompt.strip()}, "
        "centered isolated object on pure deep black background, crisp glowing wireframe "
        "contours, technical volumetric lighting, symmetrical clean silhouette, no text"
    )

    if not api_key:
        try:
            from memory.config_manager import get_gemini_key
            api_key = get_gemini_key()
        except Exception:
            api_key = None

    mode = "procedural_fallback"
    if api_key:
        try:
            from google import genai
            from google.genai import types as gtypes

            client = genai.Client(api_key=api_key)
            for model_name in ("imagen-3.0-generate-002", "imagen-4.0-generate-001"):
                try:
                    resp = client.models.generate_images(
                        model=model_name,
                        prompt=styled_prompt,
                        config=gtypes.GenerateImagesConfig(number_of_images=1),
                    )
                    imgs = getattr(resp, "generated_images", None) or []
                    if imgs and getattr(imgs[0], "image", None) is not None:
                        raw = imgs[0].image.image_bytes
                        if raw:
                            out_path.write_bytes(raw)
                            mode = model_name
                            break
                except Exception:
                    continue
        except Exception:
            pass

    if not out_path.exists():
        _synthesize_procedural_hologram(prompt, out_path)

    resolved = artifact_registry.register_artifact(out_path, kind="holo_image", label=prompt[:60])
    return Path(resolved), mode


# ── Interactive 3D Multi-Layer Holographic Canvas ────────────────────────────

class Holo3DCanvas(QWidget):
    """Renders any 2D image as an interactive exploded 3D hologram with skeleton layers."""

    def __init__(self, palette_fn=None, parent=None):
        super().__init__(parent)
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._yaw = -0.32
        self._pitch = 0.22
        self._zoom = 1.0
        self._explode = 0.18
        self._auto_spin = True
        self._drag_last: QPointF | None = None

        self._layers: list[tuple[float, QImage]] = []     # (normalized Z, RGBA slice)
        self._skel_pts: np.ndarray | None = None          # (N, 3) normalized skeleton contour pts
        self._cloud_pts: np.ndarray | None = None         # (M, 3) normalized point cloud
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
            self._yaw += 0.009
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
        self._yaw, self._pitch, self._zoom, self._explode = -0.32, 0.22, 1.0, 0.18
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
        # Normalize working resolution for smooth real-time 3D rendering
        max_dim = 340
        if max(img.width(), img.height()) > max_dim:
            img = img.scaled(max_dim, max_dim, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        w, h = img.width(), img.height()
        ptr = img.bits()
        ptr.setsize(img.sizeInBytes())
        rgba = np.frombuffer(ptr, dtype=np.uint8).reshape((h, w, 4)).copy()
        rgb = rgba[:, :, :3]
        gray = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.float32) / 255.0

        # Depth estimation from smoothed luminance + local edge salience
        if _CV2:
            blur = cv2.GaussianBlur(gray, (9, 9), 0)
            edges = cv2.Canny((gray * 255).astype(np.uint8), 55, 145).astype(np.float32) / 255.0
            depth = np.clip(0.75 * blur + 0.25 * cv2.GaussianBlur(edges, (5, 5), 0), 0.0, 1.0)
        else:
            depth = gray
            edges = (np.abs(np.diff(gray, axis=1, prepend=gray[:, :1])) +
                     np.abs(np.diff(gray, axis=0, prepend=gray[:1, :])) > 0.18).astype(np.float32)

        # Build 4 depth-sliced RGBA holographic planes + 1 front skeletal edge plane
        self._layers = []
        bins = [(-0.85, 0.06, 0.30, 0.55), (-0.30, 0.28, 0.54, 0.72),
                (0.25, 0.52, 0.78, 0.86), (0.78, 0.72, 1.01, 0.96)]
        for z_norm, lo, hi, alpha_gain in bins:
            mask = (depth >= lo) & (depth < hi) & (gray > 0.08)
            layer = np.zeros((h, w, 4), dtype=np.uint8)
            layer[mask, 0] = np.clip(rgb[mask, 0] * 0.65 + 20, 0, 255).astype(np.uint8)
            layer[mask, 1] = np.clip(rgb[mask, 1] * 0.95 + 45, 0, 255).astype(np.uint8)
            layer[mask, 2] = np.clip(rgb[mask, 2] * 1.0 + 70, 0, 255).astype(np.uint8)
            layer[mask, 3] = np.clip(depth[mask] * 225 * alpha_gain, 0, 235).astype(np.uint8)
            qi = QImage(layer.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            self._layers.append((z_norm, qi))

        # Front skeleton wireframe contour layer
        skel = np.zeros((h, w, 4), dtype=np.uint8)
        em = edges > 0.25
        skel[em] = (150, 252, 255, 225)
        self._layers.append((1.15, QImage(skel.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()))

        # Sample 3D skeleton & volumetric point cloud
        ys, xs = np.nonzero(em)
        if xs.size > 0:
            step = max(1, xs.size // 420)
            xs_s, ys_s = xs[::step], ys[::step]
            nx = (xs_s / max(1, w - 1) - 0.5) * 2.0
            ny = (ys_s / max(1, h - 1) - 0.5) * 2.0
            nz = (depth[ys_s, xs_s] - 0.5) * 1.6
            self._skel_pts = np.stack([nx, ny, nz], axis=1).astype(np.float32)
        else:
            self._skel_pts = None

        cy_i, cx_i = np.nonzero(gray > 0.20)
        if cx_i.size > 0:
            step = max(1, cx_i.size // 260)
            xs_c, ys_c = cx_i[::step], cy_i[::step]
            nx = (xs_c / max(1, w - 1) - 0.5) * 2.0
            ny = (ys_c / max(1, h - 1) - 0.5) * 2.0
            nz = (depth[ys_c, xs_c] - 0.5) * 2.1
            self._cloud_pts = np.stack([nx, ny, nz], axis=1).astype(np.float32)
        else:
            self._cloud_pts = None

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
        fov = 4.2
        persp = fov / max(1.2, fov - z2)
        return cx + x1 * scale * persp, cy + y2 * scale * persp, z2, persp

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        W, H = self.width(), self.height()
        cx, cy = W * 0.5, H * 0.5
        scale = min(W, H) * 0.30 * self._zoom

        # Deep space glass backdrop + subtle radial emitter glow
        halo = QRadialGradient(cx, cy + H * 0.18, max(W, H) * 0.55)
        halo.setColorAt(0.0, _rgba(p["PRI"], 46))
        halo.setColorAt(0.55, _rgba(p["DARK"], 145))
        halo.setColorAt(1.0, _rgba("#00040a", 195))
        pt.fillRect(self.rect(), halo)

        # Perspective floor grid
        pt.setPen(QPen(_rgba(p["PRI"], 42), 0.8))
        for g in np.linspace(-1.6, 1.6, 9):
            a = self._project_pt(float(g), 1.18, -1.6, cx, cy, scale)
            b = self._project_pt(float(g), 1.18, 1.6, cx, cy, scale)
            pt.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
            c = self._project_pt(-1.6, 1.18, float(g), cx, cy, scale)
            d = self._project_pt(1.6, 1.18, float(g), cx, cy, scale)
            pt.drawLine(QPointF(c[0], c[1]), QPointF(d[0], d[1]))

        if not self._layers:
            pt.setPen(_rgba(p["PRI"], 190))
            pt.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
            pt.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                        "Enter a prompt and click GENERATE 3D\nor click OPEN IMAGE")
            return

        # Bounding cube skeleton expands with explode factor
        sep = 0.25 + self._explode * 1.15
        corners = [(-1.02, -1.02, -sep), (1.02, -1.02, -sep), (1.02, 1.02, -sep), (-1.02, 1.02, -sep),
                   (-1.02, -1.02, sep), (1.02, -1.02, sep), (1.02, 1.02, sep), (-1.02, 1.02, sep)]
        proj_c = [self._project_pt(*c, cx, cy, scale) for c in corners]
        cube_edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                      (0, 4), (1, 5), (2, 6), (3, 7)]
        pt.setPen(QPen(_rgba(p["PRI"], 88), 1.0, Qt.PenStyle.DashLine))
        for i, j in cube_edges:
            pt.drawLine(QPointF(proj_c[i][0], proj_c[i][1]), QPointF(proj_c[j][0], proj_c[j][1]))

        # Depth-sort layers back-to-front after yaw/pitch
        ordered = []
        for z_norm, qi in self._layers:
            z_off = z_norm * sep * 0.78
            c_p = self._project_pt(0.0, 0.0, z_off, cx, cy, scale)
            ordered.append((c_p[2], z_off, qi))
        ordered.sort(key=lambda t: t[0])

        # Draw Z-axis exploded planes via 3-point affine QTransform mapping of rotated rectangle
        from PyQt6.QtGui import QPolygonF, QTransform
        for _zcam, z_off, qi in ordered:
            p_tl = self._project_pt(-1.0, -1.0, z_off, cx, cy, scale)
            p_tr = self._project_pt(1.0, -1.0, z_off, cx, cy, scale)
            p_br = self._project_pt(1.0, 1.0, z_off, cx, cy, scale)
            p_bl = self._project_pt(-1.0, 1.0, z_off, cx, cy, scale)
            src = QPolygonF([QPointF(0, 0), QPointF(qi.width(), 0),
                             QPointF(qi.width(), qi.height()), QPointF(0, qi.height())])
            dst = QPolygonF([QPointF(p_tl[0], p_tl[1]), QPointF(p_tr[0], p_tr[1]),
                             QPointF(p_br[0], p_br[1]), QPointF(p_bl[0], p_bl[1])])
            tf = QTransform()
            if QTransform.quadToQuad(src, dst, tf):
                pt.save()
                pt.setTransform(tf)
                pt.setOpacity(0.88)
                pt.drawImage(0, 0, qi)
                pt.restore()
            pt.setPen(QPen(_rgba(p["PRI"], 65), 0.9))
            pt.drawPolygon(dst)

        # Skeleton brake rays connecting separated layers
        if self._explode > 0.12 and self._skel_pts is not None:
            n_rays = min(40, len(self._skel_pts))
            idx_step = max(1, len(self._skel_pts) // n_rays)
            pt.setPen(QPen(_rgba(p["PRI"], int(30 + 95 * self._explode)), 0.7))
            for k in range(0, len(self._skel_pts), idx_step):
                sx, sy, _sz = self._skel_pts[k]
                back = self._project_pt(float(sx), float(sy), -sep * 0.65, cx, cy, scale)
                front = self._project_pt(float(sx), float(sy), sep * 0.9, cx, cy, scale)
                pt.drawLine(QPointF(back[0], back[1]), QPointF(front[0], front[1]))

        # Volumetric 3D point cloud particles
        if self._cloud_pts is not None:
            spread = 0.45 + self._explode * 1.15
            for px, py, pz in self._cloud_pts:
                sx, sy, sz, _per = self._project_pt(float(px), float(py), float(pz) * spread, cx, cy, scale)
                al = int(max(45, min(230, 120 + sz * 70)))
                pt.setBrush(_rgba(p["WHITE"] if sz > 0.35 else p["PRI"], al))
                pt.setPen(Qt.PenStyle.NoPen)
                pt.drawEllipse(QPointF(sx, sy), 1.35, 1.35)

        # Mini gesture hand skeleton HUD overlay (top-right corner)
        if self._hand_pts:
            ox, oy, ow, oh = W - 96, 10, 84, 62
            pt.setBrush(_rgba(p["DARK"], 165))
            pt.setPen(QPen(_rgba(p["GREEN"], 180), 1.0))
            pt.drawRoundedRect(QRectF(ox, oy, ow, oh), 4, 4)
            pt.setBrush(QColor(p["GREEN"]))
            pt.setPen(Qt.PenStyle.NoPen)
            for hpts in self._hand_pts:
                for hx, hy in hpts:
                    pt.drawEllipse(QPointF(ox + (1.0 - hx) * ow, oy + hy * oh), 1.6, 1.6)

        # Status readout
        pt.setPen(_rgba(p["TEXT_MED"], 210))
        pt.setFont(QFont("Courier New", 7))
        st = f"YAW {math.degrees(self._yaw) % 360:5.1f}°  PITCH {math.degrees(self._pitch):+4.1f}°  ZOOM {self._zoom:.2f}x  SEP {self._explode:.0%}"
        if self._hand_status:
            st += f"  |  {self._hand_status}"
        pt.drawText(QRectF(8, H - 18, W - 16, 16), Qt.AlignmentFlag.AlignLeft, st)


# ── Floating Holographic 3D Studio Window ────────────────────────────────────

class HoloImageStudioWidget(HoloFloatWidget):
    """Floating holographic window: 3D image generator + viewer + webcam hand gestures."""

    _gesture_sig = pyqtSignal(dict)
    _gen_done_sig = pyqtSignal(str, str)

    def __init__(self, palette_fn=None, parent=None, logger_cb=None):
        super().__init__("3D HOLO STUDIO", palette_fn=palette_fn, parent=parent, resizable=True)
        self._min_resize = QSize(420, 360)
        self._logger_cb = logger_cb or (lambda _m: None)
        self._gesture_stop = threading.Event()
        self._gesture_running = False
        self._current_path: Path | None = None
        self.resize(560, 470)

        self._gesture_sig.connect(self._on_gesture_data)
        self._gen_done_sig.connect(self._on_gen_done)

        bl = self.body_layout()
        # Prompt + generate bar
        top = QHBoxLayout()
        top.setSpacing(5)
        self._prompt_in = QLineEdit()
        self._prompt_in.setPlaceholderText("Describe a 3D hologram (e.g. Iron Man arc reactor core)…")
        self._prompt_in.setFixedHeight(26)
        self._prompt_in.setFont(QFont("Courier New", 8))
        self._prompt_in.setStyleSheet(
            "QLineEdit { background: rgba(0, 18, 28, 175); color: #e8f8ff; "
            "border: 1px solid #008fb8; border-radius: 3px; padding: 0 7px; }"
        )
        self._prompt_in.returnPressed.connect(lambda: self.generate_async(self._prompt_in.text()))
        top.addWidget(self._prompt_in, 1)

        def _btn(txt: str) -> QPushButton:
            b = QPushButton(txt)
            b.setFixedHeight(26)
            b.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(0, 34, 50, 175); color: #c8f0ff; "
                "border: 1px solid #008fb8; border-radius: 3px; padding: 0 8px; }"
                "QPushButton:hover { border-color: #ffffff; }"
            )
            return b

        self._gen_btn = _btn("✦ GENERATE 3D")
        self._gen_btn.clicked.connect(lambda: self.generate_async(self._prompt_in.text()))
        top.addWidget(self._gen_btn)

        open_btn = _btn("📂 OPEN")
        open_btn.clicked.connect(self._browse_image)
        top.addWidget(open_btn)
        bl.addLayout(top)

        self.canvas = Holo3DCanvas(palette_fn=palette_fn, parent=self)
        bl.addWidget(self.canvas, 1)

        # Controls bar (explode slider, gestures toggle, reset, reveal)
        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        sep_lbl = QLabel("SKELETON SEP")
        sep_lbl.setFont(QFont("Courier New", 6, QFont.Weight.Bold))
        sep_lbl.setStyleSheet("color: #7ac8e0; background: transparent;")
        ctrl.addWidget(sep_lbl)

        self._explode_sl = QSlider(Qt.Orientation.Horizontal)
        self._explode_sl.setRange(0, 100)
        self._explode_sl.setValue(18)
        self._explode_sl.setFixedWidth(100)
        self._explode_sl.valueChanged.connect(lambda v: self.canvas.set_transform(explode=v / 100.0))
        ctrl.addWidget(self._explode_sl)

        self._gest_btn = _btn("✋ GESTURES: OFF")
        self._gest_btn.clicked.connect(self.toggle_gestures)
        ctrl.addWidget(self._gest_btn)

        rst_btn = _btn("↺ RESET")
        rst_btn.clicked.connect(lambda: (self.canvas.reset_view(), self._explode_sl.setValue(18)))
        ctrl.addWidget(rst_btn)

        rev_btn = _btn("⌖ EXPLORER")
        rev_btn.clicked.connect(self._reveal_current)
        ctrl.addWidget(rev_btn)
        bl.addLayout(ctrl)

        self._status_lbl = QLabel("Ready — mouse drag rotates, scroll zooms, slider separates skeleton layers.")
        self._status_lbl.setFont(QFont("Courier New", 7))
        self._status_lbl.setStyleSheet("color: #6ab8d4; background: transparent;")
        bl.addWidget(self._status_lbl)
        self.hide()

    def generate_async(self, prompt: str) -> None:
        p = (prompt or "cybernetic reactor core").strip()
        self._gen_btn.setEnabled(False)
        self._status_lbl.setText(f"Synthesizing 3D hologram for '{p[:40]}'…")
        self.show()
        self.raise_()

        def work():
            try:
                out_path, mode = generate_holo_image(p)
                self._gen_done_sig.emit(str(out_path), mode)
            except Exception as e:
                self._gen_done_sig.emit("", f"error:{e}")

        threading.Thread(target=work, daemon=True, name="holo-gen").start()

    def _on_gen_done(self, path_str: str, mode: str) -> None:
        self._gen_btn.setEnabled(True)
        if not path_str:
            self._status_lbl.setText(f"Generation failed: {mode}")
            return
        self.open_image(path_str)
        src_note = "Imagen 3D" if "imagen" in mode else "Procedural 3D Hologram"
        self._status_lbl.setText(f"Saved ({src_note}): {path_str}")
        self._logger_cb(f"SYS: 3D hologram created at {path_str} ({src_note}).")

    def open_image(self, path_str: str) -> bool:
        p = Path(path_str)
        if self.canvas.load_image(p):
            self._current_path = p
            self._status_lbl.setText(f"Loaded: {p}")
            self.show()
            self.raise_()
            return True
        self._status_lbl.setText(f"Could not load image: {path_str}")
        return False

    def _browse_image(self) -> None:
        start = str(artifact_registry.HOLO_IMAGES_DIR if artifact_registry.HOLO_IMAGES_DIR.exists()
                    else artifact_registry.DEFAULT_PROJECTS_ROOT)
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Hologram Image", start,
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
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
            self._gest_btn.setText("✋ GESTURES: ON")
            self._status_lbl.setText("Starting webcam hand-gesture tracking…")
            threading.Thread(target=self._gesture_loop, daemon=True, name="holo-gestures").start()
        elif not enable and self._gesture_running:
            self._gesture_stop.set()
            self._gesture_running = False
            self._gest_btn.setText("✋ GESTURES: OFF")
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
                min_hand_detection_confidence=0.55,
                min_hand_presence_confidence=0.55,
                min_tracking_confidence=0.55,
            )
            landmarker = mp.tasks.vision.HandLandmarker.create_from_options(opts)
            backend = cv2.CAP_DSHOW if platform.system() == "Windows" else cv2.CAP_ANY
            cap = cv2.VideoCapture(0, backend)
            if not cap.isOpened():
                cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                self._gesture_sig.emit({"error": "No webcam available"})
                return

            while not self._gesture_stop.wait(0.05) and cap.isOpened():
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
                    # Palm center -> rotation (yaw/pitch)
                    palm_x = float(h0[9].x)
                    palm_y = float(h0[9].y)
                    yaw = (0.5 - palm_x) * 4.2
                    pitch = (palm_y - 0.5) * 2.0
                    # Thumb tip (4) <-> Index tip (8) pinch -> zoom
                    pinch = math.hypot(float(h0[4].x - h0[8].x), float(h0[4].y - h0[8].y))
                    zoom = max(0.55, min(2.4, 0.55 + pinch * 6.5))
                    # Finger splay or two-hand spread -> skeleton brake separation
                    if len(res.hand_landmarks) >= 2:
                        h1 = res.hand_landmarks[1]
                        spread = math.hypot(float(h0[9].x - h1[9].x), float(h0[9].y - h1[9].y))
                        explode = max(0.0, min(1.0, (spread - 0.12) * 2.2))
                    else:
                        tips = [h0[i] for i in (4, 8, 12, 16, 20)]
                        avg_d = sum(math.hypot(float(t.x - h0[0].x), float(t.y - h0[0].y)) for t in tips) / 5.0
                        explode = max(0.0, min(1.0, (avg_d - 0.16) * 4.2))
                    self._gesture_sig.emit({
                        "yaw": yaw, "pitch": pitch, "zoom": zoom, "explode": explode,
                        "hands": hands_out,
                        "status": f"HANDS:{len(hands_out)} PINCH→ZOOM SPLAY→SEP",
                    })
                else:
                    self._gesture_sig.emit({"hands": [], "status": "Show hand to control"})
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
            self._gest_btn.setText("✋ GESTURES: OFF")
            self._status_lbl.setText(f"Gesture tracker stopped: {data['error']}")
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
