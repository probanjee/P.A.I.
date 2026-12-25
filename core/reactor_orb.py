"""
High-fidelity 3D gyroscopic reactor orb renderer for the P.A.I. HUD centrepiece.

Built to match the supplied reference orb footage in both configurations:
  * Front-facing assembled circular reactor (deep black void, neon pink/red
    central concentric energy ring pair, radial micro-comb, asymmetric sharp
    white/ice-cyan technical arcs, calibrated outer dial with dense white ticks
    and major crimson ticks, outer micro-segment ring with red arc accent and
    curved ``PAI // CORE 01`` marking, four diagonal ``//`` double-bar brackets,
    fine dotted outer halo, hairline center crosshair reticle, and central
    ``P.A.I.`` identity).
  * Expanded 3D gyroscopic configuration along a diagonal energy axis (coaxial
    depth separation matching the reference side view, subtle independent ring
    inclinations, independent rotation speeds/directions, depth-cued front and
    rear sections, glowing diagonal laser axis, front focal reticle, orbiting
    3D particle cloud, and translucent anchored ``P.A.I.`` identity).

Pure software QPainter + NumPy (matching ``core.avatar.HoloAvatar``): zero
OpenGL context requirement, zero new dependencies, deterministic time parameter
for frame-accurate visual validation, and smooth optical bloom via layered
``CompositionMode_Plus`` strokes.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

import numpy as np
from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QTransform,
)

# ── Default palette (overridden live by theme/state colors passed to paint()) ─
BG_HEX = "#020205"            # deep obsidian black background
BG_COLOR = QColor(2, 2, 5)

NEON_DEEP = (0, 128, 178)     # fallback wide glow sheath (matches default #00d4ff)
NEON_PINK = (0, 212, 255)     # fallback primary energy ring
NEON_HOT = (118, 232, 255)    # fallback hot inner transition
NEON_CORE = (232, 250, 255)   # fallback crisp filament core
CRIMSON = (20, 178, 255)      # fallback outer dial major ticks, arc & laser
CRIMSON_DEEP = (0, 108, 172)  # fallback outer laser bloom sheath
WHITE_PURE = (248, 252, 255)  # sharp white highlights & center logo
ICE_WHITE = (214, 236, 248)   # cool technical arc highlight
ICE_CYAN = (152, 200, 224)    # subtle arc halo
REAR_SLATE = (92, 128, 150)   # depth-cued rear sections


def _derive_palette(primary: tuple[int, int, int],
                    accent: tuple[int, int, int] | None = None) -> dict[str, tuple[int, int, int]]:
    """Build a cohesive optical neon ramp from ``primary`` (and optional ``accent``)."""
    pr = primary
    if accent is None:
        # Subtle richer derivative of primary for major ticks / laser / bottom arc
        accent = (
            max(0, min(255, int(pr[0] * 0.96))),
            max(0, min(255, int(pr[1] * 0.78))),
            max(0, min(255, int(pr[2] * 0.94))),
        )
    return {
        "deep": (int(pr[0] * 0.64), int(pr[1] * 0.64), int(pr[2] * 0.64)),
        "main": pr,
        "hot": _mix_rgb(pr, (255, 255, 255), 0.46),
        "core": _mix_rgb(pr, (255, 255, 255), 0.88),
        "acc": accent,
        "acc_deep": (int(accent[0] * 0.62), int(accent[1] * 0.62), int(accent[2] * 0.62)),
        "ice": _mix_rgb(ICE_WHITE, pr, 0.14),
        "ice_h": _mix_rgb(ICE_CYAN, pr, 0.18),
        "rear": _mix_rgb(REAR_SLATE, pr, 0.12),
        "white": WHITE_PURE,
    }

# ── Perspective & timeline constants ─────────────────────────────────────────
_CAM_D = 4.9                  # camera distance in orb-radius units
_LOOP_SEC = 16.0              # full seamless animation cycle duration

# Phase boundaries (seconds within [0, _LOOP_SEC))
_T_FRONT_END = 2.80           # Phase 1: front-facing assembled hold
_T_ACTIVATE_END = 4.30        # Phase 2: central energy activation
_T_SEPARATE_END = 6.60        # Phase 3: outer ring separation + camera orbit
_T_GYRO_END = 9.80            # Phase 4: 3D gyroscopic rotation
_T_ENERGY_END = 12.20         # Phase 5: orbital energy movement
_T_CONVERGE_END = 14.40       # Phase 6: ring convergence + return to frontal
                              # Phase 7: exact front reconstruction (14.40–16.00)

# Reference three-quarter camera pose (yaw right sends +Z rear dial to upper-right;
# 62.5° matches the ~0.45 ellipse aspect ratio measured from 30d_exp3d_f650.png)
_HERO_YAW_DEG = 62.5
_HERO_PITCH_DEG = 9.5
_HERO_ROLL_DEG = -26.0        # tilts Z axis lower-left -> upper-right (~-28° ref)


def _clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else x)


def _smootherstep(x: float) -> float:
    """C2-continuous smooth easing on [0, 1] (zero velocity & accel at ends)."""
    u = _clamp01(x)
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def _smoothstep(x: float) -> float:
    u = _clamp01(x)
    return u * u * (3.0 - 2.0 * u)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _qc(rgb: tuple[int, int, int], alpha: float) -> QColor:
    a = int(max(0.0, min(255.0, alpha * 255.0)))
    return QColor(rgb[0], rgb[1], rgb[2], a)


def _mix_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    u = _clamp01(t)
    return (
        int(a[0] + (b[0] - a[0]) * u),
        int(a[1] + (b[1] - a[1]) * u),
        int(a[2] + (b[2] - a[2]) * u),
    )


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=np.float64)


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def _rot_z(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


@dataclass(frozen=True)
class TimelineState:
    cycle_t: float
    phase_name: str
    expand: float             # 0 = flat frontal plane, 1 = full 3D depth separation
    energy: float             # 0 = calm idle, 1 = energized activation / flow
    flow: float               # 0..1 extra orbital energy pulse intensity
    recon_flash: float        # 0..1 brief lock-in flash during reconstruction
    yaw_rad: float
    pitch_rad: float
    roll_rad: float
    logo_alpha: float         # 1.0 crisp frontal, ~0.46 subtle anchored 3D identity
    logo_scale: float         # 1.0 frontal, ~0.62 compact inside 3D anchor ring
    axis_alpha: float         # 0.0 hidden frontal, 1.0 bright 3D diagonal beam
    bracket_lock: float       # 1.0 snapped to exact 45° diagonals, 0.0 free orbit


def evaluate_timeline(t: float) -> TimelineState:
    """Pure function mapping continuous time ``t`` (seconds) to pose & energies."""
    ct = t % _LOOP_SEC

    expand = 0.0
    energy = 0.0
    flow = 0.0
    recon_flash = 0.0
    yaw_d = 0.0
    pitch_d = 0.0
    roll_d = 0.0
    bracket_lock = 1.0

    if ct < _T_FRONT_END:
        # Phase 1: perfectly frontal assembled reactor, subtle living pulse
        phase_name = "front_assembled"
        energy = 0.08 + 0.06 * math.sin(ct * (2.0 * math.pi / _T_FRONT_END))
        bracket_lock = 1.0
    elif ct < _T_ACTIVATE_END:
        # Phase 2: central energy activation while camera remains dead frontal
        phase_name = "central_activation"
        u = _smootherstep((ct - _T_FRONT_END) / (_T_ACTIVATE_END - _T_FRONT_END))
        energy = _lerp(0.10, 1.00, u)
        flow = 0.35 * u
        expand = 0.04 * u * u
        bracket_lock = 1.0 - 0.15 * u
    elif ct < _T_SEPARATE_END:
        # Phase 3: outer ring separation + smooth orbit to three-quarter camera
        phase_name = "outer_separation"
        u = _smootherstep((ct - _T_ACTIVATE_END) / (_T_SEPARATE_END - _T_ACTIVATE_END))
        expand = _lerp(0.04, 1.00, u)
        energy = _lerp(1.00, 0.72, u)
        flow = _lerp(0.35, 0.45, u)
        yaw_d = _HERO_YAW_DEG * u
        pitch_d = _HERO_PITCH_DEG * u
        roll_d = _HERO_ROLL_DEG * u
        bracket_lock = 0.85 * (1.0 - u)
    elif ct < _T_GYRO_END:
        # Phase 4: sustained 3D gyroscopic rotation (deliberate subtle camera drift)
        phase_name = "gyro_rotation_3d"
        u = (ct - _T_SEPARATE_END) / (_T_GYRO_END - _T_SEPARATE_END)
        s = math.sin(u * math.pi)
        expand = 1.0
        energy = 0.72 + 0.14 * s
        flow = 0.48 + 0.18 * math.sin(u * 2.0 * math.pi)
        yaw_d = _HERO_YAW_DEG + 4.5 * math.sin(u * 2.0 * math.pi)
        pitch_d = _HERO_PITCH_DEG + 2.2 * math.sin(u * math.pi)
        roll_d = _HERO_ROLL_DEG - 1.5 * math.sin(u * math.pi)
        bracket_lock = 0.0
    elif ct < _T_ENERGY_END:
        # Phase 5: high-clarity orbital energy movement along rings & diagonal axis
        phase_name = "orbital_energy"
        u = (ct - _T_GYRO_END) / (_T_ENERGY_END - _T_GYRO_END)
        env = math.sin(u * math.pi)
        expand = 1.0
        energy = 0.78 + 0.22 * env
        flow = 0.65 + 0.35 * env
        yaw_d = _HERO_YAW_DEG - 6.0 * _smootherstep(u)
        pitch_d = _HERO_PITCH_DEG - 1.8 * math.sin(u * math.pi)
        roll_d = _HERO_ROLL_DEG + 1.2 * _smootherstep(u)
        bracket_lock = 0.0
    elif ct < _T_CONVERGE_END:
        # Phase 6: coordinated ring convergence + exact return to frontal orientation
        phase_name = "ring_convergence"
        u = _smootherstep((ct - _T_ENERGY_END) / (_T_CONVERGE_END - _T_ENERGY_END))
        expand = 1.0 - u
        energy = _lerp(0.78, 0.50, u)
        flow = _lerp(0.65, 0.15, u)
        yaw_d = _lerp(_HERO_YAW_DEG - 6.0, 0.0, u)
        pitch_d = _lerp(_HERO_PITCH_DEG, 0.0, u)
        roll_d = _lerp(_HERO_ROLL_DEG + 1.2, 0.0, u)
        bracket_lock = u
    else:
        # Phase 7: exact front-facing reactor reconstruction with crisp lock-in flash
        phase_name = "front_reconstruction"
        u = (ct - _T_CONVERGE_END) / (_LOOP_SEC - _T_CONVERGE_END)
        expand = 0.0
        # Brief luminous lock pulse peaking near u=0.22 then easing to Phase 1 idle
        recon_flash = math.exp(-((u - 0.18) / 0.20) ** 2) * (1.0 - _smoothstep(max(0.0, (u - 0.55) / 0.45)))
        energy = _lerp(0.50, 0.08, _smootherstep(u)) + 0.38 * recon_flash
        flow = 0.15 * (1.0 - _smootherstep(u))
        yaw_d = 0.0
        pitch_d = 0.0
        roll_d = 0.0
        bracket_lock = 1.0

    # Keep central P.A.I. identity razor-sharp in frontal view and softly
    # anchored inside the expanded 3D torus so the diagonal laser & rings shine.
    logo_alpha = _lerp(1.0, 0.36, _smoothstep(expand))
    logo_scale = _lerp(1.0, 0.56, _smoothstep(expand))
    axis_alpha = _smoothstep((expand - 0.08) / 0.55)

    return TimelineState(
        cycle_t=ct,
        phase_name=phase_name,
        expand=expand,
        energy=energy,
        flow=flow,
        recon_flash=recon_flash,
        yaw_rad=math.radians(yaw_d),
        pitch_rad=math.radians(pitch_d),
        roll_rad=math.radians(roll_d),
        logo_alpha=logo_alpha,
        logo_scale=logo_scale,
        axis_alpha=axis_alpha,
        bracket_lock=bracket_lock,
    )


def _select_logo_font() -> str:
    """Pick the sharpest geometric bold display typeface installed locally."""
    available = set(QFontDatabase.families())
    for name in ("Bahnschrift", "Eurostile", "Orbitron", "Bank Gothic",
                 "Franklin Gothic Heavy", "Segoe UI Black", "Impact",
                 "Consolas", "Arial Black"):
        if name in available:
            return name
    return "Arial"


def _select_micro_font() -> str:
    available = set(QFontDatabase.families())
    for name in ("Bahnschrift", "Consolas", "Segoe UI", "Courier New"):
        if name in available:
            return name
    return "Courier New"


def _build_pai_vector_path(px_height: float) -> tuple[QPainterPath, QRectF]:
    """Build bespoke kinetic geometric vector letterforms for ``P.A.I.``.

    Eliminates system-font dependency so the central identity renders identically
    across Windows/macOS/Linux and headless offscreen renderers with razor-sharp
    anti-aliased bevels inspired by the reference wordmark's energy.
    """
    h = 100.0
    sw = 18.0       # stroke thickness in design units
    path = QPainterPath()

    def poly(pts: list[tuple[float, float]]) -> None:
        sub = QPainterPath()
        sub.moveTo(pts[0][0], pts[0][1])
        for x, y in pts[1:]:
            sub.lineTo(x, y)
        sub.closeSubpath()
        path.addPath(sub)

    def dot(x: float) -> None:
        # Sharp slanted square node dot on baseline
        poly([(x, h - 18.0), (x + 15.0, h - 18.0), (x + 15.0, h), (x, h)])

    # ── P ── (x: 0..64)
    # Outer silhouette with crisp counter hole via OddEvenFill
    p_outer = QPainterPath()
    p_outer.setFillRule(Qt.FillRule.OddEvenFill)
    p_outer.moveTo(0.0, h)
    p_outer.lineTo(0.0, 0.0)
    p_outer.lineTo(50.0, 0.0)
    p_outer.lineTo(66.0, 14.0)
    p_outer.lineTo(66.0, 44.0)
    p_outer.lineTo(50.0, 58.0)
    p_outer.lineTo(sw, 58.0)
    p_outer.lineTo(sw, h)
    p_outer.closeSubpath()
    # Counter cavity inside P bowl
    p_outer.moveTo(sw, 17.0)
    p_outer.lineTo(44.0, 17.0)
    p_outer.lineTo(48.0, 22.0)
    p_outer.lineTo(48.0, 36.0)
    p_outer.lineTo(44.0, 41.0)
    p_outer.lineTo(sw, 41.0)
    p_outer.closeSubpath()
    path.addPath(p_outer)

    dot(74.0)

    # ── A ── (x: 98..178) — angular stealth peak + crisp detached crossbar
    a_legs = QPainterPath()
    a_legs.setFillRule(Qt.FillRule.OddEvenFill)
    a_legs.moveTo(98.0, h)
    a_legs.lineTo(131.0, 0.0)
    a_legs.lineTo(149.0, 0.0)
    a_legs.lineTo(182.0, h)
    a_legs.lineTo(161.0, h)
    a_legs.lineTo(140.0, 28.0)
    a_legs.lineTo(119.0, h)
    a_legs.closeSubpath()
    path.addPath(a_legs)
    # Detached floating energy crossbar inside A
    poly([(121.0, 62.0), (159.0, 62.0), (163.0, 77.0), (117.0, 77.0)])

    dot(190.0)

    # ── I ── (x: 217..239) — bold slanted blade with subtle top/bottom cuts
    poly([
        (216.0, 0.0), (242.0, 0.0), (242.0, 12.0), (238.0, 16.0),
        (238.0, h - 16.0), (242.0, h - 12.0), (242.0, h), (216.0, h),
        (216.0, h - 12.0), (220.0, h - 16.0), (220.0, 16.0), (216.0, 12.0),
    ])

    dot(252.0)

    # Scale to requested pixel height and apply crisp kinetic forward slant (-9.5°)
    scale = px_height / h
    xform = QTransform()
    xform.scale(scale, scale)
    xform.shear(-0.168, 0.0)
    sheared = xform.map(path)
    sheared.setFillRule(Qt.FillRule.OddEvenFill)
    bounds = sheared.boundingRect()
    centered = QTransform().translate(-bounds.center().x(), -bounds.center().y()).map(sheared)
    centered.setFillRule(Qt.FillRule.OddEvenFill)
    return centered, centered.boundingRect()


def _make_glow_sprite(size: int, rgb: tuple[int, int, int],
                      stops: list[tuple[float, float]]) -> QPixmap:
    """Pre-render a crisp radial glow sprite with exact optical falloff."""
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = size * 0.5
    grad = QRadialGradient(c, c, c)
    for pos, alpha in stops:
        grad.setColorAt(pos, _qc(rgb, alpha))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    p.drawRect(0, 0, size, size)
    p.end()
    return QPixmap.fromImage(img)


class _DrawItem:
    __slots__ = ("z", "kind", "data")

    def __init__(self, z: float, kind: int, data):
        self.z = z
        self.kind = kind
        self.data = data


# Item kinds for fast integer dispatch in the depth-sorted painter
_K_POLYLINE = 0    # (QPolygonF, color_tuple, width, alpha, additive)
_K_LINE = 1        # (x0, y0, x1, y1, color_tuple, width, alpha, additive)
_K_DOT = 2         # (x, y, rad, color_tuple, alpha, flare, additive)
_K_TEXT = 3        # (x, y, angle_deg, ch, color_tuple, size_px, alpha)
_K_LINE_BATCH = 4  # (lines[QLineF], color_tuple, width, alpha, additive)
_K_DOT_BATCH = 5   # (pts[QPointF], dia, color_tuple, alpha, additive)


def _exp_rate(dt: float, tau: float) -> float:
    return 1.0 - math.exp(-max(0.0, dt) / max(1e-4, tau))


def _awake_timeline(state: str, amp: float, speaking: bool, muted: bool) -> TimelineState:
    """Front-facing assembled pose used whenever P.A.I. is not sleeping."""
    if muted:
        energy, flow = 0.04, 0.0
    elif speaking:
        energy, flow = 0.50 + 0.42 * amp, 0.45 + 0.25 * amp
    elif state in ("THINKING", "PROCESSING"):
        energy, flow = 0.72, 0.65
    elif state == "LISTENING":
        energy, flow = 0.34 + 0.38 * amp, 0.24
    else:
        energy, flow = 0.12, 0.05
    return TimelineState(
        cycle_t=0.0,
        phase_name="front_active",
        expand=0.0,
        energy=energy,
        flow=flow,
        recon_flash=0.0,
        yaw_rad=0.0,
        pitch_rad=0.0,
        roll_rad=0.0,
        logo_alpha=1.0,
        logo_scale=1.0,
        axis_alpha=0.0,
        bracket_lock=1.0,
    )


def _blend_timeline(cur: TimelineState, tgt: TimelineState, k: float) -> TimelineState:
    return TimelineState(
        cycle_t=tgt.cycle_t,
        phase_name=tgt.phase_name,
        expand=_lerp(cur.expand, tgt.expand, k),
        energy=_lerp(cur.energy, tgt.energy, k),
        flow=_lerp(cur.flow, tgt.flow, k),
        recon_flash=_lerp(cur.recon_flash, tgt.recon_flash, k),
        yaw_rad=_lerp(cur.yaw_rad, tgt.yaw_rad, k),
        pitch_rad=_lerp(cur.pitch_rad, tgt.pitch_rad, k),
        roll_rad=_lerp(cur.roll_rad, tgt.roll_rad, k),
        logo_alpha=_lerp(cur.logo_alpha, tgt.logo_alpha, k),
        logo_scale=_lerp(cur.logo_scale, tgt.logo_scale, k),
        axis_alpha=_lerp(cur.axis_alpha, tgt.axis_alpha, k),
        bracket_lock=_lerp(cur.bracket_lock, tgt.bracket_lock, k),
    )


class ReactorOrb:
    """Reference-faithful 3D gyroscopic P.A.I. reactor orb renderer.

    The full 16-second 3D gyroscopic transformation plays while P.A.I. is
    ``SLEEPING``; when awake (``LISTENING``, ``THINKING``, ``PROCESSING``,
    ``SPEAKING``, etc.) it smoothly converges back to the exact front-facing
    assembled reactor and tints itself to the active HUD theme/state colour.

    Lifecycle mirrors ``core.avatar.HoloAvatar``:
        orb = ReactorOrb(label="P.A.I.")
        orb.step(dt, amp=..., speaking=..., muted=..., state=...)
        orb.paint(painter, cx, cy, r, W, H, primary=..., accent=...)
    """

    def __init__(self, label: str = "P.A.I.") -> None:
        self._label = self._format_label(label)
        self._time = 0.0
        self._sleep_time = 0.0
        self._spin_time = 0.0
        self._amp = 0.0
        self._speaking = False
        self._muted = False
        self._state = "READY"
        self._was_sleeping = False
        self._manual_time = False
        self._pose: TimelineState = _awake_timeline("READY", 0.0, False, False)
        self._cur_primary: tuple[int, int, int] = NEON_PINK
        self._cur_accent: tuple[int, int, int] = CRIMSON
        self._color_ready = False
        self._emotion: str = "calm"
        self._emo_intensity: float = 0.0
        self._emo_spin_mult: float = 1.0
        self._emo_energy: float = 0.0
        self._emo_flow: float = 0.0
        self._emo_tint: tuple[int, int, int] = NEON_PINK
        self._emo_tint_mix: float = 0.0

        # Precompute unit-circle lookup tables
        self._n_ring = 144
        self._theta_ring = np.linspace(0.0, 2.0 * math.pi, self._n_ring + 1)
        self._cos_ring = np.cos(self._theta_ring)
        self._sin_ring = np.sin(self._theta_ring)

        # Deterministic tick templates so marks never flicker or jump
        rng = random.Random(20261219)

        # Inner pink/magenta energy comb ticks (dense around r = 0.562–0.618)
        self._comb_n = 144
        self._comb_ang = np.linspace(0.0, 2.0 * math.pi, self._comb_n, endpoint=False)
        self._comb_len = np.array([
            0.022 + 0.026 * (0.5 + 0.5 * math.sin(i * 0.42)) + rng.uniform(-0.006, 0.012)
            for i in range(self._comb_n)
        ])
        self._comb_mask = np.array([
            1.0 if (i % 2 == 0 or (i % 12 in (1, 3, 5, 7))) else 0.55
            for i in range(self._comb_n)
        ])

        # Outer calibrated dial ring ticks (r = 0.822) — crisp white micro ticks + 16 crimson majors
        self._dial_n = 144
        self._dial_ang = np.linspace(0.0, 2.0 * math.pi, self._dial_n, endpoint=False)
        # Skip tiny narrow gap right where bottom curved text sits (246..294 deg) on minor density only
        self._dial_is_major = np.array([(i % 9 == 0) for i in range(self._dial_n)])
        self._dial_is_mid = np.array([(i % 3 == 0 and i % 9 != 0) for i in range(self._dial_n)])

        # Outer micro-segment dotted circumference (r = 0.902)
        self._outer_dot_n = 180
        self._outer_dot_ang = np.linspace(0.0, 2.0 * math.pi, self._outer_dot_n, endpoint=False)

        # Far-rear gossamer dotted halo ring (r = 1.075, z = +0.96)
        self._halo_dot_n = 144
        self._halo_dot_ang = np.linspace(0.0, 2.0 * math.pi, self._halo_dot_n, endpoint=False)

        # 3D floating particle cloud (spherical/cylindrical shell around the orb)
        # Tuple: (radius, angle0, z0, speed, radial_bob, size, kind: 0=white, 1=pink, 2=glint)
        self._particles = []
        # Sparse halo motes visible even in frontal view (r = 0.94..1.16)
        for i in range(18):
            ang = i * (2.0 * math.pi / 18.0) + rng.uniform(-0.18, 0.18)
            rad = rng.uniform(0.95, 1.19)
            z0 = rng.uniform(-0.42, 0.42)
            spd = rng.uniform(0.06, 0.16) * (1.0 if i % 2 == 0 else -1.0)
            sz = rng.uniform(0.85, 1.35)
            kind = 2 if i in (2, 7, 13) else (1 if i % 5 == 0 else 0)
            self._particles.append((rad, ang, z0, spd, rng.uniform(0.0, 6.28), sz, kind, 1.0))
        # Expanded 3D depth particles (fade in smoothly with expand)
        for i in range(74):
            ang = rng.uniform(0.0, 2.0 * math.pi)
            rad = rng.uniform(0.58, 1.24)
            z0 = rng.uniform(-1.08, 1.08)
            spd = rng.uniform(0.08, 0.34) * (1.0 if rng.random() > 0.45 else -1.0)
            sz = rng.uniform(0.75, 1.45)
            rpick = rng.random()
            kind = 2 if rpick > 0.88 else (1 if rpick > 0.62 else 0)
            self._particles.append((rad, ang, z0, spd, rng.uniform(0.0, 6.28), sz, kind, 0.0))

        # Cached fonts, paths, sprites, and background vignette
        self._logo_family = _select_logo_font()
        self._micro_family = _select_micro_font()
        self._logo_path_cache: tuple[float, QPainterPath, QRectF] | None = None
        self._micro_adv_cache: dict[tuple[int, str], float] = {}
        self._micro_ascent_cache: dict[int, float] = {}
        # Precomputed NumPy arrays for vectorized 3D particle transforms
        self._p_rad = np.array([pt[0] for pt in self._particles], dtype=np.float64)
        self._p_ang0 = np.array([pt[1] for pt in self._particles], dtype=np.float64)
        self._p_z0 = np.array([pt[2] for pt in self._particles], dtype=np.float64)
        self._p_spd = np.array([pt[3] for pt in self._particles], dtype=np.float64)
        self._p_bob = np.array([pt[4] for pt in self._particles], dtype=np.float64)
        self._p_sz = np.array([pt[5] for pt in self._particles], dtype=np.float64)
        self._p_kind = np.array([pt[6] for pt in self._particles], dtype=np.int32)
        self._p_always = np.array([pt[7] for pt in self._particles], dtype=np.float64)
        # Dynamic glow sprite caches keyed by quantized (r, g, b)
        self._glow_lg_cache: dict[tuple[int, int, int], QPixmap] = {}
        self._glow_sm_cache: dict[tuple[int, int, int], QPixmap] = {}
        self._glow_white_sm = _make_glow_sprite(
            48, WHITE_PURE,
            [(0.0, 1.0), (0.18, 0.72), (0.45, 0.14), (1.0, 0.0)],
        )
        self._bg_cache: QPixmap | None = None
        self._bg_key: tuple[int, int] | None = None

    def _get_glow_lg(self, rgb: tuple[int, int, int]) -> QPixmap:
        key = (rgb[0] >> 3, rgb[1] >> 3, rgb[2] >> 3)
        pm = self._glow_lg_cache.get(key)
        if pm is None:
            if len(self._glow_lg_cache) > 16:
                self._glow_lg_cache.clear()
            qrgb = (min(255, key[0] * 8 + 4), min(255, key[1] * 8 + 4), min(255, key[2] * 8 + 4))
            pm = _make_glow_sprite(
                256, qrgb,
                [(0.0, 0.40), (0.28, 0.26), (0.54, 0.11), (0.78, 0.03), (1.0, 0.0)],
            )
            self._glow_lg_cache[key] = pm
        return pm

    def _get_glow_sm(self, rgb: tuple[int, int, int]) -> QPixmap:
        key = (rgb[0] >> 3, rgb[1] >> 3, rgb[2] >> 3)
        pm = self._glow_sm_cache.get(key)
        if pm is None:
            if len(self._glow_sm_cache) > 24:
                self._glow_sm_cache.clear()
            qrgb = (min(255, key[0] * 8 + 4), min(255, key[1] * 8 + 4), min(255, key[2] * 8 + 4))
            pm = _make_glow_sprite(
                48, qrgb,
                [(0.0, 1.0), (0.23, 0.60), (0.51, 0.14), (1.0, 0.0)],
            )
            self._glow_sm_cache[key] = pm
        return pm

    @staticmethod
    def _is_sleeping(state: str, speaking: bool) -> bool:
        return (state or "").strip().upper() == "SLEEPING" and not speaking

    @staticmethod
    def _format_label(name: str) -> str:
        raw = (name or "P.A.I.").strip().upper()
        if raw in ("PAI", "P.A.I", "P.A.I."):
            return "P.A.I."
        return raw

    def set_label(self, name: str) -> None:
        formatted = self._format_label(name)
        if formatted != self._label:
            self._label = formatted
            self._logo_path_cache = None

    def set_time(self, t: float, *, amp: float = 0.0, speaking: bool = False,
                 muted: bool = False, state: str = "SLEEPING") -> None:
        """Deterministically pose the orb at timestamp ``t`` (used for validation)."""
        self._manual_time = True
        self._time = float(t)
        self._sleep_time = float(t)
        self._spin_time = float(t)
        self._amp = max(0.0, min(1.0, float(amp)))
        self._speaking = bool(speaking)
        self._muted = bool(muted)
        self._state = state or "READY"
        self._was_sleeping = self._is_sleeping(self._state, self._speaking)
        if self._was_sleeping:
            self._pose = evaluate_timeline(self._sleep_time)
        else:
            self._pose = _awake_timeline(self._state, self._amp, self._speaking, self._muted)

    def set_emotion(self, emotion: str, intensity: float = 0.85) -> None:
        self._emotion = (emotion or "calm").strip().lower()
        self._emo_intensity = max(0.0, min(1.0, float(intensity)))

    def step(self, dt: float, amp: float = 0.0, *, speaking: bool = False,
             muted: bool = False, state: str = "READY",
             emotion: str | None = None, emo_intensity: float | None = None) -> None:
        clamped_dt = min(0.08, max(0.0, float(dt)))
        self._manual_time = False
        self._time += clamped_dt
        self._amp = max(0.0, min(1.0, float(amp)))
        self._speaking = bool(speaking)
        self._muted = bool(muted)
        self._state = state or "READY"
        if emotion is not None:
            self._emotion = (emotion or "calm").strip().lower()
        if emo_intensity is not None:
            self._emo_intensity = max(0.0, min(1.0, float(emo_intensity)))

        sleeping = self._is_sleeping(self._state, self._speaking)
        if sleeping and not self._was_sleeping:
            # Start the 3D gyroscopic sequence cleanly from assembled frontal Phase 1
            self._sleep_time = 0.0
        self._was_sleeping = sleeping

        if sleeping:
            self._sleep_time += clamped_dt
            tgt = evaluate_timeline(self._sleep_time)
            # Quick smooth entry when coming off an awake state; exact timeline otherwise
            k = _exp_rate(clamped_dt, 0.22)
            self._pose = _blend_timeline(self._pose, tgt, k) if abs(self._pose.expand - tgt.expand) > 0.015 else tgt
            rate = 0.55 if muted else 0.90
            ek = _exp_rate(clamped_dt, 0.35)
            self._emo_spin_mult += (1.0 - self._emo_spin_mult) * ek
            self._emo_energy += (0.0 - self._emo_energy) * ek
            self._emo_flow += (0.0 - self._emo_flow) * ek
            self._emo_tint_mix += (0.0 - self._emo_tint_mix) * ek
        else:
            from core.emotion import orb_emotion_params
            sp_m, en_b, fl_b, t_rgb, t_mix = orb_emotion_params(
                self._emotion, 0.0 if muted else self._emo_intensity
            )
            ek = _exp_rate(clamped_dt, 0.28)
            self._emo_spin_mult += (sp_m - self._emo_spin_mult) * ek
            self._emo_energy += (en_b - self._emo_energy) * ek
            self._emo_flow += (fl_b - self._emo_flow) * ek
            self._emo_tint = t_rgb
            self._emo_tint_mix += (t_mix - self._emo_tint_mix) * ek

            tgt = _awake_timeline(self._state, self._amp, self._speaking, self._muted)
            k = _exp_rate(clamped_dt, 0.26)
            self._pose = _blend_timeline(self._pose, tgt, k)
            # Snap exact zero once settled so front view is mathematically symmetrical
            if self._pose.expand < 0.002 and abs(self._pose.yaw_rad) < 0.002:
                self._pose = tgt
            if muted:
                rate = 0.35
            elif speaking:
                rate = 1.35 * self._emo_spin_mult
            elif self._state in ("THINKING", "PROCESSING"):
                rate = 1.65 * self._emo_spin_mult
            elif self._state == "LISTENING":
                rate = 1.15 * self._emo_spin_mult
            else:
                rate = 0.85 * self._emo_spin_mult

        self._spin_time += clamped_dt * rate

    @property
    def current_time(self) -> float:
        return self._time

    def timeline_state(self) -> TimelineState:
        return self._pose

    # ── 3D math helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _project(pts_cam: np.ndarray, cx: float, cy: float, r: float):
        """Perspective-project Nx3 camera-space points (+Z away from viewer)."""
        z = pts_cam[:, 2]
        denom = np.maximum(0.65, _CAM_D + z)
        scale = _CAM_D / denom
        sx = cx + pts_cam[:, 0] * scale * r
        sy = cy + pts_cam[:, 1] * scale * r
        return sx, sy, z, scale

    @staticmethod
    def _depth_cue(z_val: float, expand: float) -> tuple[float, float]:
        """Return (alpha_factor, tint_to_rear) from camera-space Z depth.

        In frontal view (expand == 0) everything stays uniformly sharp (1.0, 0.0).
        In 3D view front sections sharpen toward 1.0 while rear sections fade
        gracefully to ~0.34 and shift subtly cooler.
        """
        if expand <= 0.001:
            return 1.0, 0.0
        # Camera-space z typically spans ~[-1.3, +1.3] when fully expanded
        u = _clamp01((z_val + 0.95) / 1.95)   # 0 = closest front, 1 = furthest back
        w = _smoothstep(expand)
        a_fac = _lerp(1.0, _lerp(1.12, 0.34, u), w)
        rear_mix = u * 0.72 * w
        return a_fac, rear_mix

    # ── Background & logo caches ─────────────────────────────────────────────

    def _get_bg(self, W: int, H: int) -> QPixmap:
        key = (W, H)
        if self._bg_cache is not None and self._bg_key == key:
            return self._bg_cache
        pm = QPixmap(max(1, W), max(1, H))
        pm.fill(BG_COLOR)
        # Barely perceptible deep obsidian-indigo falloff toward corners so
        # the void feels cinematic and deep black (matching ref video monitor).
        bp = QPainter(pm)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing)
        rad = max(W, H) * 0.62
        g = QRadialGradient(W * 0.5, H * 0.5, rad)
        g.setColorAt(0.0, QColor(12, 5, 13))
        g.setColorAt(0.45, QColor(5, 3, 8))
        g.setColorAt(1.0, QColor(1, 1, 3))
        bp.setPen(Qt.PenStyle.NoPen)
        bp.setBrush(QBrush(g))
        bp.drawRect(0, 0, W, H)
        bp.end()
        self._bg_cache = pm
        self._bg_key = key
        return pm

    def _get_logo_path(self, px_size: float) -> tuple[QPainterPath, QRectF]:
        qsize = round(max(12.0, px_size), 1)
        if self._logo_path_cache is not None and self._logo_path_cache[0] == qsize:
            return self._logo_path_cache[1], self._logo_path_cache[2]

        if self._label == "P.A.I.":
            centered, cbounds = _build_pai_vector_path(qsize)
            self._logo_path_cache = (qsize, centered, cbounds)
            return centered, cbounds

        font = QFont(self._logo_family)
        font.setPixelSize(int(round(qsize)))
        font.setBold(True)
        font.setWeight(QFont.Weight.Black)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108.0)

        path = QPainterPath()
        path.addText(0.0, 0.0, font, self._label)
        sheared = QTransform(1.0, 0.0, -0.15, 1.0, 0.0, 0.0).map(path)
        bounds = sheared.boundingRect()
        centered = QTransform().translate(-bounds.center().x(), -bounds.center().y()).map(sheared)
        cbounds = centered.boundingRect()
        self._logo_path_cache = (qsize, centered, cbounds)
        return centered, cbounds

    # ── Geometry emitter helpers ─────────────────────────────────────────────

    def _ring_points_cam(self, rad: float, angles: np.ndarray, z_local: float,
                         R_ring: np.ndarray, R_cam: np.ndarray) -> np.ndarray:
        """Transform ring points of radius ``rad`` at depth ``z_local`` into camera space."""
        local = np.empty((len(angles), 3), dtype=np.float64)
        local[:, 0] = np.cos(angles) * rad
        local[:, 1] = np.sin(angles) * rad
        local[:, 2] = 0.0
        # Apply ring's own spin/gyro inclination, then shift along assembly Z axis,
        # then rotate the whole assembly by the camera orientation.
        world = local @ R_ring.T
        world[:, 2] += z_local
        return world @ R_cam.T

    def _emit_arc_chunks(self, items: list[_DrawItem], pts_cam: np.ndarray,
                         cx: float, cy: float, r: float, expand: float,
                         base_rgb: tuple[int, int, int], rear_rgb: tuple[int, int, int],
                         width_px: float, alpha: float,
                         additive: bool = False, chunk: int = 32) -> None:
        """Split a projected curve into depth-sorted chunks with minimal Python overhead."""
        sx, sy, zs, sc = self._project(pts_cam, cx, cy, r)
        sxl = sx.tolist()
        syl = sy.tolist()
        zsl = zs.tolist()
        scl = sc.tolist()
        n = len(zsl)
        # In front-facing pose (expand ~ 0), all curve points share identical depth;
        # emitting a single QPolygonF avoids unnecessary multi-pass polyline splits.
        eff_chunk = n if expand < 0.03 else max(chunk, 30)
        i = 0
        while i < n - 1:
            j = n - 1 if i + eff_chunk >= n else i + eff_chunk
            zm = 0.5 * (zsl[i] + zsl[j])
            sm = 0.5 * (scl[i] + scl[j])
            a_fac, rmix = self._depth_cue(zm, expand)
            col = _mix_rgb(base_rgb, rear_rgb, rmix)
            poly = QPolygonF([QPointF(sxl[k], syl[k]) for k in range(i, j + 1)])
            items.append(_DrawItem(
                zm, _K_POLYLINE,
                (poly, col, max(0.6, width_px * (0.82 + 0.24 * sm)), alpha * a_fac, additive),
            ))
            i = j

    def _emit_glow_arc(self, items: list[_DrawItem], rad: float, start_rad: float,
                       span_rad: float, z_local: float, R_ring: np.ndarray,
                       R_cam: np.ndarray, cx: float, cy: float, r: float,
                       expand: float, s: float,
                       outer_rgb: tuple[int, int, int],
                       mid_rgb: tuple[int, int, int],
                       core_rgb: tuple[int, int, int],
                       rear_rgb: tuple[int, int, int],
                       glow_w: float, core_w: float, intensity: float,
                       steps: int | None = None,
                       end_caps: bool = False,
                       cap_len: float = 0.022) -> None:
        """Emit a razor-sharp multi-pass glowing neon arc in 3D space."""
        if steps is None:
            steps = max(8, int(abs(span_rad) / (2.0 * math.pi) * 96))
        ang = np.linspace(start_rad, start_rad + span_rad, steps + 1)
        pts_cam = self._ring_points_cam(rad, ang, z_local, R_ring, R_cam)
        chunk_g = 24
        chunk_c = 16

        # Optical bloom layers (wide additive haze -> medium -> sharp hot core)
        self._emit_arc_chunks(items, pts_cam, cx, cy, r, expand, outer_rgb, rear_rgb,
                              glow_w * 2.45 * s, 0.11 * intensity, additive=True, chunk=chunk_g)
        self._emit_arc_chunks(items, pts_cam, cx, cy, r, expand, mid_rgb, rear_rgb,
                              glow_w * 1.15 * s, 0.26 * intensity, additive=True, chunk=chunk_g)
        self._emit_arc_chunks(items, pts_cam, cx, cy, r, expand, mid_rgb, rear_rgb,
                              glow_w * 0.56 * s, 0.62 * intensity, additive=True, chunk=chunk_c)
        self._emit_arc_chunks(items, pts_cam, cx, cy, r, expand, core_rgb, rear_rgb,
                              core_w * s, 0.98 * intensity, additive=False, chunk=chunk_c)

        if end_caps:
            for eang in (start_rad, start_rad + span_rad):
                ca, sa = math.cos(eang), math.sin(eang)
                local = np.array([
                    [ca * (rad - cap_len), sa * (rad - cap_len), 0.0],
                    [ca * (rad + cap_len), sa * (rad + cap_len), 0.0],
                ], dtype=np.float64)
                w = local @ R_ring.T
                w[:, 2] += z_local
                pc = w @ R_cam.T
                sx, sy, zs, sc = self._project(pc, cx, cy, r)
                zm = float(np.mean(zs))
                a_fac, rmix = self._depth_cue(zm, expand)
                col = _mix_rgb(core_rgb, rear_rgb, rmix)
                items.append(_DrawItem(
                    zm, _K_LINE,
                    (float(sx[0]), float(sy[0]), float(sx[1]), float(sy[1]),
                     col, max(0.8, 1.35 * s * sc[0]), 0.85 * intensity * a_fac, False),
                ))

    def _emit_radial_ticks(self, items: list[_DrawItem], r_in: np.ndarray | float,
                           r_out: np.ndarray | float, angles: np.ndarray,
                           z_local: float, R_ring: np.ndarray, R_cam: np.ndarray,
                           cx: float, cy: float, r: float, expand: float,
                           rgb: tuple[int, int, int], rear_rgb: tuple[int, int, int],
                           width_px: float, alpha: float | np.ndarray,
                           additive: bool = False) -> None:
        n = len(angles)
        if n == 0:
            return
        ca = np.cos(angles)
        sa = np.sin(angles)
        ri = np.full(n, r_in) if np.isscalar(r_in) else r_in
        ro = np.full(n, r_out) if np.isscalar(r_out) else r_out
        al = np.full(n, alpha) if np.isscalar(alpha) else alpha

        p0 = np.stack([ca * ri, sa * ri, np.zeros(n)], axis=1)
        p1 = np.stack([ca * ro, sa * ro, np.zeros(n)], axis=1)
        w0 = p0 @ R_ring.T
        w1 = p1 @ R_ring.T
        w0[:, 2] += z_local
        w1[:, 2] += z_local
        c0 = w0 @ R_cam.T
        c1 = w1 @ R_cam.T
        x0, y0, z0, sc0 = self._project(c0, cx, cy, r)
        x1, y1, z1, _ = self._project(c1, cx, cy, r)

        x0l, y0l, z0l = x0.tolist(), y0.tolist(), z0.tolist()
        x1l, y1l, z1l = x1.tolist(), y1.tolist(), z1.tolist()
        all_a = al.tolist()
        sc0l = sc0.tolist()

        # Bucket ticks by depth sector + alpha level so drawLines() batches
        # 144 ticks into ~6 fast C++ calls while preserving 3D depth sorting.
        n_alpha_buckets = 1 if np.isscalar(alpha) else 5
        n_z_buckets = 1 if expand < 0.03 else 6
        z_min = float(np.min(0.5 * (z0 + z1)))
        z_max = float(np.max(0.5 * (z0 + z1)))
        z_span = max(1e-4, z_max - z_min)
        buckets: dict[tuple[int, int], list] = {}
        for k in range(n):
            ak = all_a[k]
            if ak <= 0.015:
                continue
            zm = 0.5 * (z0l[k] + z1l[k])
            zb = 0 if n_z_buckets == 1 else min(n_z_buckets - 1, int(((zm - z_min) / z_span) * n_z_buckets))
            ab = 0 if n_alpha_buckets == 1 else min(n_alpha_buckets - 1, int(min(0.999, max(0.0, ak)) * n_alpha_buckets))
            key = (zb, ab)
            ent = buckets.get(key)
            if ent is None:
                buckets[key] = [zm, ak, sc0l[k], 1, [QLineF(x0l[k], y0l[k], x1l[k], y1l[k])]]
            else:
                ent[0] += zm
                ent[1] += ak
                ent[2] += sc0l[k]
                ent[3] += 1
                ent[4].append(QLineF(x0l[k], y0l[k], x1l[k], y1l[k]))

        for ent in buckets.values():
            cnt = ent[3]
            zm = ent[0] / cnt
            ak = ent[1] / cnt
            sm = ent[2] / cnt
            a_fac, rmix = self._depth_cue(zm, expand)
            col = _mix_rgb(rgb, rear_rgb, rmix)
            items.append(_DrawItem(
                zm, _K_LINE_BATCH,
                (ent[4], col, max(0.55, width_px * (0.8 + 0.22 * sm)), ak * a_fac, additive),
            ))

    # ── Main paint entry point ───────────────────────────────────────────────

    def paint(self, p: QPainter, cx: float, cy: float, r: float,
              W: float = 0.0, H: float = 0.0,
              primary: QColor | tuple[int, int, int] | None = None,
              accent: QColor | tuple[int, int, int] | None = None,
              transparent: bool = True) -> None:
        if r < 24.0:
            return

        # Resolve target HUD theme/state colours and blend smoothly between states
        def _to_rgb(c: QColor | tuple[int, int, int] | None,
                    fallback: tuple[int, int, int]) -> tuple[int, int, int]:
            if c is None:
                return fallback
            if isinstance(c, QColor):
                return (c.red(), c.green(), c.blue())
            return (int(c[0]), int(c[1]), int(c[2]))

        tgt_pri = _to_rgb(primary, NEON_PINK)
        tgt_acc = _to_rgb(accent, (
            max(0, min(255, int(tgt_pri[0] * 0.96))),
            max(0, min(255, int(tgt_pri[1] * 0.78))),
            max(0, min(255, int(tgt_pri[2] * 0.94))),
        ))
        if not self._manual_time and self._emo_tint_mix > 0.01 and not self._muted:
            tgt_acc = _mix_rgb(tgt_acc, self._emo_tint, self._emo_tint_mix)
            tgt_pri = _mix_rgb(tgt_pri, self._emo_tint, self._emo_tint_mix * 0.36)
        if self._manual_time or not self._color_ready:
            self._cur_primary = tgt_pri
            self._cur_accent = tgt_acc
            self._color_ready = True
        else:
            self._cur_primary = _mix_rgb(self._cur_primary, tgt_pri, 0.16)
            self._cur_accent = _mix_rgb(self._cur_accent, tgt_acc, 0.16)

        pal = _derive_palette(self._cur_primary, self._cur_accent)

        ts = self._pose
        st = self._spin_time
        exp = ts.expand
        amp = self._amp if not self._muted else self._amp * 0.15
        mute_dim = 0.52 if self._muted else 1.0
        emo_en = 0.0 if self._manual_time else self._emo_energy
        glow_boost = max(0.45, (1.0 + 0.42 * (ts.energy + emo_en) + 0.34 * amp
                      + (0.14 if self._speaking and not self._muted else 0.0)
                      + 0.38 * ts.recon_flash) * mute_dim)
        s = max(0.45, r / 190.0)   # normalized stroke scale (ref ~190 px radius)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # 1. Background: transparent by default so the orb floats cleanly over
        #    translucent windows and Windows desktop apps without an opaque box.
        if not transparent and W > 4 and H > 4:
            p.drawPixmap(0, 0, self._get_bg(int(round(W)), int(round(H))))

        # 2. Controlled atmospheric aura right behind the central ring (active hue)
        #    Dialed lighter in transparent mode so light backdrops stay crisp.
        aura_rad = r * ((0.98 if transparent else 1.02) + 0.10 * ts.energy + 0.12 * amp)
        glow_lg = self._get_glow_lg(self._cur_primary)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        aura_base = 0.36 if transparent else 0.58
        p.setOpacity(min(0.92, (aura_base + 0.18 * ts.energy + 0.20 * amp) * mute_dim))
        p.drawPixmap(
            QRectF(cx - aura_rad, cy - aura_rad, aura_rad * 2.0, aura_rad * 2.0),
            glow_lg,
            QRectF(glow_lg.rect()),
        )
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # Camera rotation matrix (exact identity in frontal pose!)
        R_cam = _rot_z(ts.roll_rad) @ _rot_x(ts.pitch_rad) @ _rot_y(ts.yaw_rad)

        # Active theme/state palette (dimmed softly when muted)
        p_deep = _mix_rgb((24, 24, 30), pal["deep"], 0.45 if self._muted else 1.0)
        p_pink = _mix_rgb((72, 68, 76), pal["main"], 0.50 if self._muted else 1.0)
        p_hot = _mix_rgb((128, 122, 132), pal["hot"], 0.52 if self._muted else 1.0)
        p_core = _mix_rgb((196, 192, 200), pal["core"], 0.55 if self._muted else 1.0)
        p_crim = _mix_rgb((92, 60, 72), pal["acc"], 0.48 if self._muted else 1.0)
        p_crim_d = _mix_rgb((44, 28, 36), pal["acc_deep"], 0.48 if self._muted else 1.0)
        p_white = _mix_rgb((185, 196, 206), pal["white"], 0.62 if self._muted else 1.0)
        p_ice = _mix_rgb((135, 162, 178), pal["ice"], 0.58 if self._muted else 1.0)
        p_ice_h = _mix_rgb((92, 126, 146), pal["ice_h"], 0.56 if self._muted else 1.0)
        p_rear = _mix_rgb((48, 64, 78), pal["rear"], 0.65 if self._muted else 1.0)
        sprite_hot = self._get_glow_sm(p_hot)
        sprite_acc = self._get_glow_sm(p_crim)

        items: list[_DrawItem] = []

        # ── Layer 0: Diagonal Energy Axis & Far-Front Focal Reticle ──────────
        if ts.axis_alpha > 0.01:
            ax_a = ts.axis_alpha * mute_dim
            z_span = 1.24 * exp
            # Split axis into segments so rear half sorts behind center, front half in front
            n_ax = 16
            zs_local = np.linspace(-z_span, z_span, n_ax + 1)
            pts_w = np.stack([np.zeros(n_ax + 1), np.zeros(n_ax + 1), zs_local], axis=1)
            pts_c = pts_w @ R_cam.T
            sx, sy, zs, sc = self._project(pts_c, cx, cy, r)
            for i in range(n_ax):
                zm = 0.5 * float(zs[i] + zs[i + 1])
                # Taper brightness softly at extreme tips
                u_tip = abs(0.5 * (zs_local[i] + zs_local[i + 1])) / max(0.01, z_span)
                tip_env = 1.0 - 0.62 * (u_tip ** 2.2)
                e_a = ax_a * tip_env * (0.78 + 0.25 * ts.flow)
                x0, y0, x1, y1 = float(sx[i]), float(sy[i]), float(sx[i + 1]), float(sy[i + 1])
                items.append(_DrawItem(zm, _K_LINE, (x0, y0, x1, y1, p_crim_d, 6.2 * s, 0.14 * e_a, True)))
                items.append(_DrawItem(zm, _K_LINE, (x0, y0, x1, y1, p_crim, 2.4 * s, 0.44 * e_a, True)))
                items.append(_DrawItem(zm, _K_LINE, (x0, y0, x1, y1, p_core, 0.9 * s, 0.72 * e_a, False)))

            # Traveling energy pulses running back & forth along the diagonal axis
            if ts.flow > 0.08:
                for k in range(3):
                    u_p = ((st * (0.55 + 0.14 * k) + k * 0.33) % 1.0)
                    zp = (u_p * 2.0 - 1.0) * z_span * 0.88
                    pc = np.array([[0.0, 0.0, zp]]) @ R_cam.T
                    px, py, pz, psc = self._project(pc, cx, cy, r)
                    env = math.sin(u_p * math.pi)
                    items.append(_DrawItem(
                        float(pz[0]), _K_DOT,
                        (float(px[0]), float(py[0]), (2.6 + 2.2 * ts.flow) * s * float(psc[0]),
                         p_hot, 0.75 * ax_a * env * ts.flow, True, True),
                    ))

            # Delicate far-front focal crosshair reticle plane (matches left end of f650!)
            ret_z = -1.04 * exp
            ret_a = ax_a * 0.30
            ret_h = 0.48
            for seg in (
                np.array([[0.0, -ret_h, ret_z], [0.0, ret_h, ret_z]]),
                np.array([[-ret_h * 0.25, 0.0, ret_z], [ret_h * 0.25, 0.0, ret_z]]),
            ):
                pc = seg @ R_cam.T
                rx, ry, rz, _ = self._project(pc, cx, cy, r)
                items.append(_DrawItem(
                    float(np.mean(rz)), _K_LINE,
                    (float(rx[0]), float(ry[0]), float(rx[1]), float(ry[1]),
                     p_ice_h, 0.85 * s, ret_a, False),
                ))
            for ty in (-ret_h, -ret_h * 0.5, 0.0, ret_h * 0.5, ret_h):
                pc = np.array([[0.0, ty, ret_z]]) @ R_cam.T
                tx, ty_s, tz, tsc = self._project(pc, cx, cy, r)
                items.append(_DrawItem(
                    float(tz[0]), _K_DOT,
                    (float(tx[0]), float(ty_s[0]), 1.15 * s * float(tsc[0]),
                     p_ice, ret_a * 1.6, False, False),
                ))

        # ── Layer 1: Inner Center Crosshair Reticle (z = 0) ──────────────────
        # Ultra-fine vertical & horizontal hairlines inside the central ring
        ret_in_a = (0.36 * (1.0 - 0.55 * exp) + 0.08 * ts.energy) * mute_dim
        if ret_in_a > 0.02:
            for seg in (
                np.array([[0.0, -0.455, 0.0], [0.0, -0.078, 0.0]]),
                np.array([[0.0, 0.078, 0.0], [0.0, 0.455, 0.0]]),
                np.array([[-0.455, 0.0, 0.0], [-0.078, 0.0, 0.0]]),
                np.array([[0.078, 0.0, 0.0], [0.455, 0.0, 0.0]]),
            ):
                pc = seg @ R_cam.T
                rx, ry, rz, _ = self._project(pc, cx, cy, r)
                items.append(_DrawItem(
                    float(np.mean(rz)), _K_LINE,
                    (float(rx[0]), float(ry[0]), float(rx[1]), float(ry[1]),
                     p_ice_h, 0.72 * s, ret_in_a, False),
                ))
            # Tiny inner target ring (r = 0.072) visible during convergence & subtle under logo
            c_pts = self._ring_points_cam(0.072, self._theta_ring[::3], 0.0, np.eye(3), R_cam)
            self._emit_arc_chunks(items, c_pts, cx, cy, r, exp, p_ice, p_rear,
                                  0.75 * s, ret_in_a * 0.85, additive=False, chunk=12)

        # ── Layer 2: Inner White-Hot / Pink Energy Ring (r = 0.478) ──────────
        # Tightly paired with main pink ring so the hero torus reads as one lush
        # glowing central anchor in 3D (matching 30d_exp3d_f650.png!).
        R_inner = (_rot_x(math.radians(3.0 * math.sin(st * 0.55) * exp))
                   @ _rot_y(math.radians(3.5 * math.cos(st * 0.42) * exp)))
        z_inner = 0.025 * exp
        pts_inner = self._ring_points_cam(0.478, self._theta_ring, z_inner, R_inner, R_cam)
        i_int = min(1.42, 0.96 * glow_boost)
        self._emit_arc_chunks(items, pts_inner, cx, cy, r, exp, p_deep, p_rear,
                              15.5 * s, 0.10 * i_int, additive=True, chunk=24)
        self._emit_arc_chunks(items, pts_inner, cx, cy, r, exp, p_pink, p_rear,
                              6.8 * s, 0.28 * i_int, additive=True, chunk=24)
        self._emit_arc_chunks(items, pts_inner, cx, cy, r, exp, p_hot, p_rear,
                              3.1 * s, 0.68 * i_int, additive=True, chunk=18)
        self._emit_arc_chunks(items, pts_inner, cx, cy, r, exp, p_core, p_rear,
                              1.45 * s, 0.98 * i_int, additive=False, chunk=18)

        # Traveling bright energy highlights along the inner ring
        for k in range(2):
            a0 = -st * 1.15 + k * math.pi
            self._emit_glow_arc(
                items, 0.478, a0, math.radians(38.0 + 18.0 * ts.energy), z_inner,
                R_inner, R_cam, cx, cy, r, exp, s,
                p_pink, p_hot, p_white, p_rear,
                glow_w=4.8, core_w=2.0, intensity=(0.64 + 0.55 * ts.energy) * mute_dim,
                steps=16,
            )

        # ── Layer 3: Primary Central Neon Pink/Red Anchor Ring (r = 0.542) ───
        # The unmistakable hero anchor at z = 0.00!
        R_anchor = np.eye(3)
        pts_main = self._ring_points_cam(0.542, self._theta_ring, 0.0, R_anchor, R_cam)
        m_int = min(1.52, 1.14 * glow_boost)
        self._emit_arc_chunks(items, pts_main, cx, cy, r, exp, p_deep, p_rear,
                              25.0 * s, 0.12 * m_int, additive=True, chunk=24)
        self._emit_arc_chunks(items, pts_main, cx, cy, r, exp, p_pink, p_rear,
                              12.5 * s, 0.28 * m_int, additive=True, chunk=24)
        self._emit_arc_chunks(items, pts_main, cx, cy, r, exp, p_pink, p_rear,
                              6.0 * s, 0.70 * m_int, additive=True, chunk=18)
        self._emit_arc_chunks(items, pts_main, cx, cy, r, exp, p_hot, p_rear,
                              3.0 * s, 0.90 * m_int, additive=True, chunk=18)
        self._emit_arc_chunks(items, pts_main, cx, cy, r, exp, p_core, p_rear,
                              1.65 * s, 0.99 * m_int, additive=False, chunk=18)

        # Secondary luminous plasma bridge between 0.478 and 0.542
        pts_mid_glow = self._ring_points_cam(0.510, self._theta_ring[::2], 0.01 * exp, R_anchor, R_cam)
        self._emit_arc_chunks(items, pts_mid_glow, cx, cy, r, exp, p_deep, p_rear,
                              11.5 * s, 0.18 * m_int, additive=True, chunk=18)

        # Dense neon pink radial energy comb ticks hugging the main ring (r = 0.562–0.618)
        spin_comb = st * 0.16
        wave = 0.5 + 0.5 * np.sin(self._comb_ang * 2.0 - st * 1.9 + 1.1)
        comb_boost = 0.48 + 0.52 * ts.energy + 0.95 * amp
        c_ro = 0.563 + self._comb_len * (0.55 + 0.50 * wave * (0.5 + amp))
        c_alpha = (0.19 + 0.54 * wave * self._comb_mask) * min(1.3, comb_boost) * mute_dim
        self._emit_radial_ticks(
            items, 0.560, c_ro, self._comb_ang, -0.01 * exp,
            _rot_z(spin_comb), R_cam, cx, cy, r, exp,
            p_pink, p_rear, 1.05 * s, c_alpha, additive=True,
        )

        # ── Layer 4: Front Inner Cool-White Segmented Ring (r = 0.522, z = -0.22) ─
        # In 3D (f650) this crisp bright ice-white arc ring hovers cleanly separated
        # from the pink anchor torus with subtle gyroscopic inclination!
        R_gyro_in = (
            _rot_x(math.radians(8.5 * exp))
            @ _rot_y(math.radians(-5.5 * exp))
            @ _rot_z(st * 0.30)
        )
        z_gyro_in = -0.23 * exp
        for start_d, span_d in ((14.0, 128.0), (168.0, 102.0), (298.0, 48.0)):
            a_gi = _lerp(0.32, 0.99, _smoothstep(exp)) * mute_dim
            self._emit_glow_arc(
                items, 0.522, math.radians(start_d), math.radians(span_d),
                z_gyro_in, R_gyro_in, R_cam, cx, cy, r, exp, s,
                p_ice_h, p_ice, p_white, p_rear,
                glow_w=3.8, core_w=2.0, intensity=a_gi,
                end_caps=False,
            )

        # ── Layer 5: Front Outer White-Cyan Technical Arc Ring (r = 0.688) ───
        # Iconic segmented arcs + tick notches visible in BOTH f150 and f650!
        R_tech_a = (
            _rot_x(math.radians(-6.5 * exp))
            @ _rot_y(math.radians(7.0 * exp))
            @ _rot_z(-st * 0.22)
        )
        z_tech_a = -0.56 * exp
        arc_specs_a = [
            (22.0, 62.0),
            (108.0, 44.0),
            (176.0, 56.0),
            (254.0, 68.0),
            (336.0, 32.0),
        ]
        tech_int = (0.90 + 0.16 * ts.energy) * mute_dim
        for start_d, span_d in arc_specs_a:
            self._emit_glow_arc(
                items, 0.688, math.radians(start_d), math.radians(span_d),
                z_tech_a, R_tech_a, R_cam, cx, cy, r, exp, s,
                p_ice_h, p_ice, p_white, p_rear,
                glow_w=4.3, core_w=2.15, intensity=tech_int,
                end_caps=True, cap_len=0.019,
            )
        # Small bright rectangular technical blocks sitting just on the arc ring (ref f150!)
        blk_angs = np.radians(np.array([18.0, 88.0, 156.0, 232.0, 322.0]))
        self._emit_radial_ticks(
            items, 0.672, 0.708, blk_angs, z_tech_a,
            R_tech_a, R_cam, cx, cy, r, exp,
            p_white, p_rear, 3.2 * s, 0.90 * tech_int, additive=False,
        )

        # Companion counter-rotating thin white-cyan gimbal arcs (r = 0.648, z = -0.37)
        R_tech_b = (
            _rot_x(math.radians(11.5 * exp))
            @ _rot_y(math.radians(4.5 * exp))
            @ _rot_z(st * 0.34 + 0.6)
        )
        z_tech_b = -0.37 * exp
        for start_d, span_d in ((45.0, 74.0), (195.0, 82.0), (305.0, 34.0)):
            self._emit_glow_arc(
                items, 0.648, math.radians(start_d), math.radians(span_d),
                z_tech_b, R_tech_b, R_cam, cx, cy, r, exp, s,
                p_ice_h, p_ice, p_white, p_rear,
                glow_w=2.8, core_w=1.4, intensity=0.72 * mute_dim,
            )

        # ── Layer 6: Fine Structural Broken Circle (r = 0.728, z = -0.78) ────
        R_struct = _rot_z(st * 0.09)
        z_struct = -0.78 * exp
        for start_d, span_d in ((8.0, 68.0), (104.0, 62.0), (192.0, 76.0), (292.0, 52.0)):
            ang = np.linspace(math.radians(start_d), math.radians(start_d + span_d), 28)
            pc = self._ring_points_cam(0.728, ang, z_struct, R_struct, R_cam)
            self._emit_arc_chunks(items, pc, cx, cy, r, exp, p_ice_h, p_rear,
                                  0.95 * s, 0.44 * mute_dim, additive=False, chunk=14)

        # ── Layer 7: Rear Calibrated Dial Ring & Dense Ticks (r = 0.822) ─────
        # The large crisp tick ring sitting back-right along the axis in f650!
        R_dial = _rot_z(-st * 0.105)
        z_dial = 0.64 * exp
        # Thin outer & inner hairline guide tracks
        pc_dial = self._ring_points_cam(0.822, self._theta_ring, z_dial, R_dial, R_cam)
        self._emit_arc_chunks(items, pc_dial, cx, cy, r, exp, p_ice, p_rear,
                              0.92 * s, 0.38 * mute_dim, additive=False, chunk=18)
        pc_dial_in = self._ring_points_cam(0.772, self._theta_ring[::2], z_dial, R_dial, R_cam)
        self._emit_arc_chunks(items, pc_dial_in, cx, cy, r, exp, p_ice_h, p_rear,
                              0.65 * s, 0.20 * mute_dim, additive=False, chunk=18)

        # 144 fine white radial micro-ticks (alternating minor & medium length)
        minor_mask = ~self._dial_is_major
        r_in_minor = np.where(self._dial_is_mid[minor_mask], 0.788, 0.806)
        self._emit_radial_ticks(
            items, r_in_minor, 0.826, self._dial_ang[minor_mask], z_dial,
            R_dial, R_cam, cx, cy, r, exp,
            p_white, p_rear, 0.85 * s, 0.50 * mute_dim, additive=False,
        )
        # 16 major crimson-pink radial ticks with sharp white tips
        self._emit_radial_ticks(
            items, 0.766, 0.836, self._dial_ang[self._dial_is_major], z_dial,
            R_dial, R_cam, cx, cy, r, exp,
            p_crim, p_rear, 2.0 * s, (0.90 + 0.14 * ts.energy) * mute_dim, additive=True,
        )
        self._emit_radial_ticks(
            items, 0.776, 0.830, self._dial_ang[self._dial_is_major], z_dial,
            R_dial, R_cam, cx, cy, r, exp,
            p_core, p_rear, 0.95 * s, 0.82 * mute_dim, additive=False,
        )

        # ── Layer 8: Outer Micro-Segment Ring, Red Arc Accent & Micro-Text ───
        R_outer = _rot_z(st * 0.055)
        z_outer = 0.74 * exp
        # 180 fine dotted micro-segments along r = 0.902
        p_od = np.stack([
            np.cos(self._outer_dot_ang) * 0.902,
            np.sin(self._outer_dot_ang) * 0.902,
            np.zeros(self._outer_dot_n),
        ], axis=1)
        w_od = p_od @ R_outer.T
        w_od[:, 2] += z_outer
        c_od = w_od @ R_cam.T
        ox, oy, oz, osc = self._project(c_od, cx, cy, r)
        oxl, oyl, ozl, oscl = ox.tolist(), oy.tolist(), oz.tolist(), osc.tolist()
        oz_min = min(ozl) if ozl else 0.0
        oz_span = max(1e-4, (max(ozl) - oz_min) if ozl else 1.0)
        nz_b = 1 if exp < 0.03 else 5
        dot_buckets: dict[tuple[int, int], list] = {}
        for k in range(self._outer_dot_n):
            is_maj = 1 if k % 3 == 0 else 0
            zb = 0 if nz_b == 1 else min(nz_b - 1, int(((ozl[k] - oz_min) / oz_span) * nz_b))
            ent = dot_buckets.get((zb, is_maj))
            if ent is None:
                dot_buckets[(zb, is_maj)] = [ozl[k], oscl[k], 1, [QPointF(oxl[k], oyl[k])]]
            else:
                ent[0] += ozl[k]
                ent[1] += oscl[k]
                ent[2] += 1
                ent[3].append(QPointF(oxl[k], oyl[k]))
        for (_zb, is_maj), ent in dot_buckets.items():
            cnt = ent[2]
            zm = ent[0] / cnt
            sm = ent[1] / cnt
            a_fac, rmix = self._depth_cue(zm, exp)
            dot_a = (0.34 if is_maj else 0.18) * mute_dim * a_fac
            col = _mix_rgb(p_ice, p_rear, rmix)
            rad_d = (0.95 if is_maj else 0.68) * s * sm
            items.append(_DrawItem(zm, _K_DOT_BATCH, (ent[3], rad_d * 2.0, col, dot_a, False)))

        # Signature red/pink bottom sweeping arc + bright glowing node dot!
        # Positioned neatly at bottom (~6 o'clock = +90° in screen Y-down coords!) in frontal view
        arc_center = _lerp(math.radians(82.0 + 18.0 * math.sin(st * 0.4)),
                           math.radians(65.0) + st * 0.45,
                           1.0 - ts.bracket_lock)
        arc_span = math.radians(52.0 + 10.0 * ts.flow)
        R_red_arc = np.eye(3)
        self._emit_glow_arc(
            items, 0.908, arc_center - arc_span * 0.5, arc_span,
            z_outer, R_red_arc, R_cam, cx, cy, r, exp, s,
            p_crim_d, p_crim, p_hot, p_rear,
            glow_w=3.8, core_w=1.8, intensity=(0.88 + 0.18 * ts.flow) * mute_dim,
            steps=24,
        )
        # Glowing node dot riding on the red arc
        node_ang = arc_center + math.sin(st * 1.1) * arc_span * 0.36
        node_w = np.array([[math.cos(node_ang) * 0.908, math.sin(node_ang) * 0.908, z_outer]])
        nx, ny, nz, nsc = self._project(node_w @ R_cam.T, cx, cy, r)
        items.append(_DrawItem(
            float(nz[0]), _K_DOT,
            (float(nx[0]), float(ny[0]), 3.0 * s * float(nsc[0]),
             p_crim, 0.95 * mute_dim, True, True),
        ))

        # Curved technical micro-text ``PAI // CORE 01`` along bottom rim (replaces ROSE // CORE 01!)
        # In Y-down screen coordinates, decreasing angle sweeps left-to-right along the bottom arc.
        micro_str = "PAI // CORE 01"
        span_txt = math.radians(40.0)
        txt_ang0 = math.radians(122.0)
        txt_step = span_txt / max(1, len(micro_str) - 1)
        R_txt = _rot_z(-st * 0.04 * (1.0 - ts.bracket_lock))
        for idx, ch in enumerate(micro_str):
            if ch == " ":
                continue
            ang_ch = txt_ang0 - idx * txt_step
            pos_l = np.array([[math.cos(ang_ch) * 0.866, math.sin(ang_ch) * 0.866, 0.0]])
            tan_l = np.array([[math.sin(ang_ch), -math.cos(ang_ch), 0.0]])
            pw = pos_l @ R_txt.T
            pw[0, 2] += z_outer * 0.92
            pc = pw @ R_cam.T
            tc = (tan_l @ R_txt.T) @ R_cam.T
            tx, ty, tz, tsc = self._project(pc, cx, cy, r)
            ang_deg = math.degrees(math.atan2(float(tc[0, 1]), float(tc[0, 0])))
            a_fac, rmix = self._depth_cue(float(tz[0]), exp)
            col = _mix_rgb(p_white, p_rear, rmix)
            items.append(_DrawItem(
                float(tz[0]), _K_TEXT,
                (float(tx[0]), float(ty[0]), ang_deg, ch,
                 col, max(5.0, 7.6 * s * float(tsc[0])), 0.78 * mute_dim * a_fac),
            ))

        # ── Layer 9: Four Diagonal Double-Bar Brackets (//) at 45°/135°/225°/315° ─
        # Snap smoothly to exact 45° diagonals during frontal view & reconstruction!
        b_rot = (1.0 - ts.bracket_lock) * (st * 0.14)
        R_brk = _rot_z(b_rot)
        z_brk = 0.66 * exp
        for base_d in (45.0, 135.0, 225.0, 315.0):
            ang_b = math.radians(base_d)
            ca, sa = math.cos(ang_b), math.sin(ang_b)
            # Tangent offset produces a pair of crisp parallel bars (exact match to ref `//`!)
            tx_off, ty_off = -sa * 0.017, ca * 0.017
            for side in (-1.0, 1.0):
                p0 = np.array([ca * 0.968 + tx_off * side, sa * 0.968 + ty_off * side, 0.0])
                p1 = np.array([ca * 1.026 + tx_off * side, sa * 1.026 + ty_off * side, 0.0])
                w = np.stack([p0, p1], axis=0) @ R_brk.T
                w[:, 2] += z_brk
                pc = w @ R_cam.T
                bx, by, bz, bsc = self._project(pc, cx, cy, r)
                zm = float(np.mean(bz))
                a_fac, rmix = self._depth_cue(zm, exp)
                col = _mix_rgb(p_white, p_rear, rmix)
                items.append(_DrawItem(
                    zm, _K_LINE,
                    (float(bx[0]), float(by[0]), float(bx[1]), float(by[1]),
                     col, max(1.0, 2.2 * s * float(bsc[0])), 0.92 * mute_dim * a_fac, False),
                ))
        # Four subtle cardinal ticks at 0°/90°/180°/270°
        card_ang = np.radians(np.array([0.0, 90.0, 180.0, 270.0]))
        self._emit_radial_ticks(
            items, 0.926, 0.954, card_ang, z_brk,
            R_brk, R_cam, cx, cy, r, exp,
            p_ice, p_rear, 1.15 * s, 0.62 * mute_dim, additive=False,
        )

        # ── Layer 10: Far-Rear Gossamer Dotted Outer Halo (r = 1.075, z = +1.02) ─
        if exp > 0.04:
            z_halo = 1.02 * exp
            p_hd = np.stack([
                np.cos(self._halo_dot_ang) * 1.075,
                np.sin(self._halo_dot_ang) * 1.075,
                np.full(self._halo_dot_n, z_halo),
            ], axis=1)
            hx, hy, hz, hsc = self._project(p_hd @ R_cam.T, cx, cy, r)
            halo_env = _smoothstep(exp) * mute_dim
            hxl, hyl, hzl, hscl = hx.tolist(), hy.tolist(), hz.tolist(), hsc.tolist()
            hz_min = min(hzl) if hzl else 0.0
            hz_span = max(1e-4, (max(hzl) - hz_min) if hzl else 1.0)
            hbuckets: dict[int, list] = {}
            for k in range(self._halo_dot_n):
                zb = min(3, int(((hzl[k] - hz_min) / hz_span) * 4))
                ent = hbuckets.get(zb)
                if ent is None:
                    hbuckets[zb] = [hzl[k], hscl[k], 1, [QPointF(hxl[k], hyl[k])]]
                else:
                    ent[0] += hzl[k]
                    ent[1] += hscl[k]
                    ent[2] += 1
                    ent[3].append(QPointF(hxl[k], hyl[k]))
            for ent in hbuckets.values():
                cnt = ent[2]
                zm = ent[0] / cnt
                sm = ent[1] / cnt
                a_fac, rmix = self._depth_cue(zm, exp)
                col = _mix_rgb(p_ice_h, p_rear, rmix)
                items.append(_DrawItem(zm, _K_DOT_BATCH, (ent[3], 1.44 * s * sm, col, 0.34 * halo_env * a_fac, False)))

        # ── Layer 11: 3D Fine Dotted Particle Shell & Energy Motes (Vectorized) ──
        pa = self._p_ang0 + st * self._p_spd * (1.0 + 0.5 * ts.flow)
        rr = self._p_rad + 0.018 * np.sin(st * 0.9 + self._p_bob)
        zz = (self._p_z0 * exp) + (0.04 * exp * np.cos(st * 0.7 + self._p_bob))
        pp_cam = np.stack([np.cos(pa) * rr, np.sin(pa) * rr, zz], axis=1) @ R_cam.T
        px, py, pz, psc = self._project(pp_cam, cx, cy, r)
        exp_vis = _smoothstep((exp - 0.12) / 0.65)
        vis_arr = np.where(self._p_always > 0.5, 1.0, exp_vis)
        twinkle_arr = 0.62 + 0.38 * np.sin(st * 2.1 + self._p_bob)
        pxl, pyl, pzl, pscl = px.tolist(), py.tolist(), pz.tolist(), psc.tolist()
        visl, twl, szl, kindl = vis_arr.tolist(), twinkle_arr.tolist(), self._p_sz.tolist(), self._p_kind.tolist()
        for k in range(len(pxl)):
            vis = visl[k]
            if vis <= 0.02:
                continue
            twinkle = twl[k]
            sz = szl[k]
            kind = kindl[k]
            zk = pzl[k]
            sck = pscl[k]
            a_fac, rmix = self._depth_cue(zk, exp)
            if kind == 1:
                col = _mix_rgb(p_hot, p_rear, rmix)
                pa_val = (0.48 + 0.25 * ts.energy) * twinkle * vis * mute_dim * a_fac
                items.append(_DrawItem(
                    zk, _K_DOT,
                    (pxl[k], pyl[k], sz * 1.15 * s * sck, col, pa_val, True, True),
                ))
            elif kind == 2:
                col = _mix_rgb(p_white, p_rear, rmix)
                pa_val = (0.72 + 0.22 * ts.flow) * twinkle * vis * mute_dim * a_fac
                items.append(_DrawItem(
                    zk, _K_DOT,
                    (pxl[k], pyl[k], sz * 1.45 * s * sck, col, pa_val, True, True),
                ))
            else:
                col = _mix_rgb(p_ice, p_rear, rmix)
                pa_val = 0.48 * twinkle * vis * mute_dim * a_fac
                items.append(_DrawItem(
                    zk, _K_DOT,
                    (pxl[k], pyl[k], sz * 0.85 * s * sck, col, pa_val, False, False),
                ))

        # ── Depth sort back-to-front (largest camera Z drawn first!) ─────────
        items.sort(key=lambda it: it.z, reverse=True)

        # Render rear items (z > 0), then central P.A.I. identity, then front items (z <= 0)
        logo_drawn = False
        cur_additive = False
        pen = QPen()
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        micro_font = QFont(self._micro_family)
        micro_font.setBold(True)
        last_micro_sz = -1

        def _set_additive(on: bool) -> None:
            nonlocal cur_additive
            if on != cur_additive:
                p.setCompositionMode(
                    QPainter.CompositionMode.CompositionMode_Plus if on
                    else QPainter.CompositionMode.CompositionMode_SourceOver
                )
                cur_additive = on

        for it in items:
            if not logo_drawn and it.z <= 0.0:
                _set_additive(False)
                self._paint_logo(p, cx, cy, r, ts, p_pink, p_hot, p_white, mute_dim, amp)
                cur_additive = False
                logo_drawn = True

            k = it.kind
            if k == _K_POLYLINE:
                pts, col, wid, al, add = it.data
                if al <= 0.01:
                    continue
                _set_additive(add)
                pen.setColor(_qc(col, al))
                pen.setWidthF(wid)
                p.setPen(pen)
                p.drawPolyline(pts)
            elif k == _K_LINE:
                x0, y0, x1, y1, col, wid, al, add = it.data
                if al <= 0.01:
                    continue
                _set_additive(add)
                pen.setColor(_qc(col, al))
                pen.setWidthF(wid)
                p.setPen(pen)
                p.drawLine(QLineF(x0, y0, x1, y1))
            elif k == _K_DOT:
                x, y, rad, col, al, flare, add = it.data
                if al <= 0.015:
                    continue
                if flare:
                    _set_additive(True)
                    sprite = (sprite_acc if col == p_crim
                              else (sprite_hot if col == p_hot else self._glow_white_sm))
                    gr = rad * 2.35
                    p.setOpacity(min(1.0, al))
                    p.drawPixmap(
                        QRectF(x - gr, y - gr, gr * 2.0, gr * 2.0),
                        sprite,
                        QRectF(sprite.rect()),
                    )
                    p.setOpacity(1.0)
                else:
                    _set_additive(add)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(_qc(col, al))
                    p.drawEllipse(QPointF(x, y), rad, rad)
            elif k == _K_LINE_BATCH:
                lines_l, col, wid, al, add = it.data
                if al <= 0.01 or not lines_l:
                    continue
                _set_additive(add)
                pen.setColor(_qc(col, al))
                pen.setWidthF(wid)
                p.setPen(pen)
                p.drawLines(lines_l)
            elif k == _K_DOT_BATCH:
                pts_d, dia, col, al, add = it.data
                if al <= 0.015 or not pts_d:
                    continue
                _set_additive(add)
                pen.setColor(_qc(col, al))
                pen.setWidthF(max(0.9, dia))
                p.setPen(pen)
                p.drawPoints(QPolygonF(pts_d))
            elif k == _K_TEXT:
                x, y, ang_deg, ch, col, sz_px, al = it.data
                if al <= 0.02:
                    continue
                _set_additive(False)
                isz = max(5, int(round(sz_px)))
                if isz != last_micro_sz:
                    micro_font.setPixelSize(isz)
                    p.setFont(micro_font)
                    last_micro_sz = isz
                    if isz not in self._micro_ascent_cache:
                        self._micro_ascent_cache[isz] = QFontMetricsF(micro_font).ascent() * 0.36
                cw = self._micro_adv_cache.get((isz, ch))
                if cw is None:
                    cw = QFontMetricsF(micro_font).horizontalAdvance(ch)
                    if len(self._micro_adv_cache) > 128:
                        self._micro_adv_cache.clear()
                    self._micro_adv_cache[(isz, ch)] = cw
                p.setPen(_qc(col, al))
                p.save()
                p.translate(x, y)
                p.rotate(ang_deg)
                p.drawText(QPointF(-cw * 0.5, self._micro_ascent_cache[isz]), ch)
                p.restore()

        if not logo_drawn:
            _set_additive(False)
            self._paint_logo(p, cx, cy, r, ts, p_pink, p_hot, p_white, mute_dim, amp)

        _set_additive(False)

        # 3. Subtle reconstruction lock-in shockwave ring (very crisp & brief!)
        if ts.recon_flash > 0.04 and not self._muted:
            rf = ts.recon_flash
            _set_additive(True)
            rr = r * (0.542 + (1.0 - rf) * 0.28)
            pen.setWidthF(max(1.0, 2.8 * s * rf))
            pen.setColor(_qc(p_hot, 0.42 * rf))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rr, rr)
            _set_additive(False)

        p.restore()

    def _paint_logo(self, p: QPainter, cx: float, cy: float, r: float,
                    ts: TimelineState, p_pink: tuple[int, int, int],
                    p_hot: tuple[int, int, int], p_white: tuple[int, int, int],
                    mute_dim: float, amp: float) -> None:
        """Draw the sharp central ``P.A.I.`` identity with controlled neon pink glow."""
        alpha = ts.logo_alpha * mute_dim
        if alpha <= 0.02:
            return

        # Size relative to the inner pink ring (r * 0.478) so P.A.I. sits boldly inside
        px_base = r * 0.275 * ts.logo_scale * (1.0 + 0.03 * amp + 0.05 * ts.recon_flash)
        path, bounds = self._get_logo_path(px_base)
        # Ensure label fits cleanly inside 76% of the inner ring diameter even for long names
        max_w = r * 0.72 * ts.logo_scale
        fit = min(1.0, max_w / max(1.0, bounds.width()))

        s = max(0.45, r / 190.0)
        p.save()
        p.translate(cx, cy)
        p.scale(fit, fit)

        # Controlled optical pink/magenta bloom halo behind crisp white letterforms
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for wid, col, al in (
            (18.0 * s, p_pink, 0.085 + 0.06 * ts.energy + 0.08 * ts.recon_flash),
            (9.5 * s, p_pink, 0.16 + 0.10 * ts.energy + 0.08 * ts.recon_flash),
            (4.6 * s, p_hot, 0.28 + 0.12 * ts.energy),
            (1.8 * s, p_white, 0.20),
        ):
            pen = QPen(_qc(col, min(0.95, al * alpha)), wid / max(0.4, fit))
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        # Crisp white core fill
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qc(p_white, min(1.0, 0.98 * alpha)))
        p.drawPath(path)

        # Ultra-thin razor energy accent line sitting cleanly beneath P.A.I.
        if ts.expand < 0.85:
            line_a = (1.0 - ts.expand) * (0.55 + 0.32 * ts.energy) * alpha
            hw = bounds.width() * 0.50
            ly = bounds.bottom() + 6.0 * s
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            p.setPen(QPen(_qc(p_pink, line_a * 0.90), max(1.0, 2.4 * s) / max(0.4, fit)))
            p.drawLine(QLineF(-hw, ly, hw, ly))
            p.setPen(QPen(_qc(p_white, line_a), max(0.7, 0.95 * s) / max(0.4, fit)))
            p.drawLine(QLineF(-hw * 0.68, ly, hw * 0.68, ly))

        p.restore()
