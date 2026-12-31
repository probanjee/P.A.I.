"""Holographic New Year countdown & multi-screen firework celebration for P.A.I.

Self-contained module (PyQt6 + Python stdlib only) with:
  * 200 ms local-time watcher firing countdown at 31 Dec 23:59:00 and
    celebration at 1 Jan 00:00:00 (plus a 45 s late-start midnight window).
  * Per-year JSON marker at ~/.pai/new_year_done.json so restarts never replay.
  * Frameless translucent holographic countdown widget (top-centre primary screen).
  * 60 FPS QPainter firework celebration across ALL connected screens.
  * Standalone CLI test modes: ``--test`` and ``--celebrate``.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import random
import sys
from typing import Callable

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PyQt6.QtWidgets import QApplication, QWidget

# ── Configuration constants ───────────────────────────────────────────────────
COUNTDOWN_START_SECONDS = 60
CELEBRATION_SECONDS = 30
LATE_START_WINDOW_SECONDS = 45
OWNER_NAME = "sir"
WISHES = [
    f"May your year be spent well, {OWNER_NAME}.",
    f"May every build compile on the first try, {OWNER_NAME}.",
    f"Sharp focus, steady health, and clean victories ahead, {OWNER_NAME}.",
    f"365 new chances to architect what others only imagine, {OWNER_NAME}.",
    f"Zero unhandled exceptions and every deadline conquered cleanly, {OWNER_NAME}.",
    f"All core systems nominal — onward to an extraordinary year, {OWNER_NAME}.",
]

_MARKER_PATH = Path.home() / ".pai" / "new_year_done.json"
_CYAN = QColor("#00E5FF")
_GOLD = QColor("#FFD166")
_FIREWORK_PALETTES = (
    (QColor("#00E5FF"), QColor("#8CF7FF"), QColor("#FFFFFF")),  # Holographic Cyan
    (QColor("#FF3D81"), QColor("#FF99C8"), QColor("#FFF0F6")),  # Neon Rose
    (QColor("#FFD166"), QColor("#FFE89E"), QColor("#FFFFFF")),  # Imperial Gold
    (QColor("#7C4DFF"), QColor("#B388FF"), QColor("#F3E5F5")),  # Plasma Violet
    (QColor("#00FFA3"), QColor("#8FFFD9"), QColor("#EFFFF9")),  # Emerald Pulse
    (QColor("#FF6B35"), QColor("#FFB07F"), QColor("#FFF5EB")),  # Solar Amber
)


def _format_wish(template: str) -> str:
    try:
        return str(template).format(owner=OWNER_NAME)
    except Exception:
        return str(template)


def _read_done_year(marker_path: Path | None = None) -> int | None:
    p = marker_path or _MARKER_PATH
    try:
        if not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        yr = data.get("year") if isinstance(data, dict) else None
        return int(yr) if yr is not None else None
    except Exception:
        return None


def _write_done_year(year: int, marker_path: Path | None = None) -> None:
    p = marker_path or _MARKER_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "year": int(year),
            "celebrated_at": datetime.now().isoformat(timespec="seconds"),
        }
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def _target_year_for_moment(now: datetime) -> int:
    """Return the New Year being counted down to or celebrated at *now*."""
    if now.month == 12 and now.day == 31:
        return now.year + 1
    if now.month == 1 and now.day == 1:
        return now.year
    return now.year + 1


# ── Countdown Widget ──────────────────────────────────────────────────────────
class CountdownWidget(QWidget):
    """Frameless top-centre holographic New Year countdown panel (~30 FPS)."""

    WIDTH = 340
    HEIGHT = 150

    def __init__(self, target_year: int, total_seconds: int = COUNTDOWN_START_SECONDS):
        super().__init__(None)
        self._target_year = int(target_year)
        self._total_seconds = max(1, int(total_seconds))
        self._remaining = float(self._total_seconds)
        self._now = datetime.now()
        self._phase = 0.0
        self._last_tick = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("P.A.I. New Year Countdown")
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self._position_top_centre()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)  # ~30 FPS
        self._anim_timer.timeout.connect(self._on_anim)
        self._anim_timer.start()

    def _position_top_centre(self) -> None:
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        geo = scr.availableGeometry()
        x = geo.x() + (geo.width() - self.WIDTH) // 2
        y = geo.y() + 18
        self.move(x, y)

    def update_clock(self, remaining_seconds: float, now_dt: datetime) -> None:
        self._remaining = max(0.0, float(remaining_seconds))
        self._now = now_dt

    def _on_anim(self) -> None:
        self._phase = (self._phase + 0.06) % (math.tau * 100.0)
        self.update()

    def closeEvent(self, event) -> None:
        self._anim_timer.stop()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w, h = self.WIDTH, self.HEIGHT
        outer = QRectF(3, 3, w - 6, h - 6)

        # Dark translucent holographic glass panel
        bg_path = QPainterPath()
        bg_path.addRoundedRect(outer, 14, 14)
        p.fillPath(bg_path, QColor(5, 13, 25, 222))

        # Subtle glowing cyan frame + inner highlight line
        for pen_w, alpha in ((5.0, 28), (2.4, 70), (1.3, 225)):
            p.setPen(QPen(QColor(0, 229, 255, alpha), pen_w))
            p.drawRoundedRect(outer, 14, 14)

        inner = outer.adjusted(5, 5, -5, -5)
        p.setPen(QPen(QColor(0, 229, 255, 45), 1.0))
        p.drawRoundedRect(inner, 10, 10)

        # Corner HUD brackets
        b = 11.0
        p.setPen(QPen(QColor(0, 229, 255, 210), 2.0))
        for cx, sx, cy, sy in (
            (outer.left() + 6, 1, outer.top() + 6, 1),
            (outer.right() - 6, -1, outer.top() + 6, 1),
            (outer.left() + 6, 1, outer.bottom() - 6, -1),
            (outer.right() - 6, -1, outer.bottom() - 6, -1),
        ):
            p.drawLine(QPointF(cx, cy), QPointF(cx + sx * b, cy))
            p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * b))

        # Rotating holographic rings (left focal zone)
        rcx, rcy = 76.0, h * 0.5
        rad_out = 51.0
        rad_mid = 41.0
        rad_in = 32.0

        # Background track
        p.setPen(QPen(QColor(0, 229, 255, 45), 2.0))
        p.drawEllipse(QPointF(rcx, rcy), rad_out, rad_out)
        p.setPen(QPen(QColor(0, 229, 255, 32), 1.2))
        p.drawEllipse(QPointF(rcx, rcy), rad_in, rad_in)

        # Progress arc matching remaining seconds
        frac = max(0.0, min(1.0, self._remaining / float(self._total_seconds)))
        p.setPen(QPen(QColor(0, 229, 255, 225), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(
            QRectF(rcx - rad_out, rcy - rad_out, rad_out * 2, rad_out * 2),
            90 * 16,
            int(-360.0 * frac * 16),
        )

        # Counter-rotating segmented holographic arcs
        deg_cw = math.degrees(self._phase * 1.1) % 360.0
        deg_ccw = -math.degrees(self._phase * 1.7) % 360.0
        p.setPen(QPen(QColor(140, 247, 255, 195), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        mid_rect = QRectF(rcx - rad_mid, rcy - rad_mid, rad_mid * 2, rad_mid * 2)
        for offset in (0.0, 120.0, 240.0):
            p.drawArc(mid_rect, int((deg_cw + offset) * 16), int(62 * 16))

        p.setPen(QPen(QColor(255, 209, 102, 170), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        in_rect = QRectF(rcx - rad_in, rcy - rad_in, rad_in * 2, rad_in * 2)
        for offset in (30.0, 210.0):
            p.drawArc(in_rect, int((deg_ccw + offset) * 16), int(95 * 16))

        # Big seconds-remaining readout inside ring
        secs_disp = max(0, int(math.ceil(self._remaining)))
        f_sec = QFont("Consolas", 25, QFont.Weight.Bold)
        p.setFont(f_sec)
        sec_rect = QRectF(rcx - 38, rcy - 22, 76, 44)
        p.setPen(QColor(0, 229, 255, 95))
        p.drawText(sec_rect.translated(0, 1), Qt.AlignmentFlag.AlignCenter, f"{secs_disp:02d}")
        p.setPen(QColor(232, 252, 255))
        p.drawText(sec_rect, Qt.AlignmentFlag.AlignCenter, f"{secs_disp:02d}")

        # Right telemetry column: label, live HH:MM:SS clock, date, and P.A.I. branding
        rx = 144.0
        rw = w - rx - 18.0

        f_lbl = QFont("Consolas", 9, QFont.Weight.Bold)
        f_lbl.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.2)
        p.setFont(f_lbl)
        p.setPen(QColor(0, 229, 255, 225))
        p.drawText(QRectF(rx, 20, rw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "NEW YEAR IN")

        f_clk = QFont("Consolas", 22, QFont.Weight.Bold)
        p.setFont(f_clk)
        p.setPen(QColor(242, 252, 255))
        p.drawText(
            QRectF(rx, 42, rw, 36),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._now.strftime("%H:%M:%S"),
        )

        f_date = QFont("Consolas", 9)
        p.setFont(f_date)
        p.setPen(QColor(152, 208, 228, 210))
        date_str = f"{self._now.strftime('%d %b %Y').upper()} -> {self._target_year}"
        p.drawText(QRectF(rx, 82, rw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, date_str)

        # Divider + P.A.I. branding footer
        p.setPen(QPen(QColor(0, 229, 255, 65), 1.0))
        p.drawLine(QPointF(rx, 108), QPointF(w - 18, 108))

        f_brand = QFont("Consolas", 9, QFont.Weight.Bold)
        f_brand.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.6)
        p.setFont(f_brand)
        p.setPen(QColor(0, 229, 255, 235))
        p.drawText(QRectF(rx, 114, rw, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "P.A.I.")
        p.end()


# ── Firework Physics & Multi-Screen Celebration Overlay ───────────────────────
@dataclass
class _Rocket:
    x: float
    y: float
    vx: float
    vy: float
    target_y: float
    palette: tuple[QColor, QColor, QColor]
    trail: list[tuple[float, float]]
    spark_count: int


@dataclass
class _Spark:
    x: float
    y: float
    px: float
    py: float
    vx: float
    vy: float
    age: float
    life: float
    drag: float
    gravity: float
    size: float
    color_glow: QColor
    color_core: QColor
    twinkle: float


@dataclass
class _Shockwave:
    x: float
    y: float
    radius: float
    max_radius: float
    age: float
    life: float
    color: QColor


@dataclass
class _Star:
    nx: float
    ny: float
    size: float
    phase: float
    speed: float


class _FireworkSim:
    """Self-contained 60 FPS rocket + spark + shockwave + starfield simulation."""

    def __init__(self, width: int, height: int, duration_s: float):
        self._rng = random.Random()
        self.w = max(320, int(width))
        self.h = max(240, int(height))
        self.duration_s = max(5.0, float(duration_s))
        self.elapsed = 0.0
        self._next_launch = 0.05
        self.rockets: list[_Rocket] = []
        self.sparks: list[_Spark] = []
        self.shockwaves: list[_Shockwave] = []
        self.stars: list[_Star] = [
            _Star(
                nx=self._rng.random(),
                ny=self._rng.random() * 0.88,
                size=0.9 + self._rng.random() * 1.8,
                phase=self._rng.random() * math.tau,
                speed=1.2 + self._rng.random() * 2.8,
            )
            for _ in range(95)
        ]

    def resize(self, width: int, height: int) -> None:
        self.w = max(320, int(width))
        self.h = max(240, int(height))

    def _spawn_rocket(self) -> None:
        x = self.w * (0.10 + 0.80 * self._rng.random())
        y = float(self.h + 10)
        target_y = self.h * (0.16 + 0.42 * self._rng.random())
        travel = max(140.0, y - target_y)
        # Launch speed sized so gravity peaks right around target_y
        g_rocket = 260.0
        vy = -math.sqrt(2.0 * g_rocket * travel) * (0.98 + 0.06 * self._rng.random())
        vx = (self._rng.random() - 0.5) * 140.0
        palette = self._rng.choice(_FIREWORK_PALETTES)
        spark_count = self._rng.randint(90, 150)
        self.rockets.append(
            _Rocket(
                x=x, y=y, vx=vx, vy=vy,
                target_y=target_y,
                palette=palette,
                trail=[(x, y)],
                spark_count=spark_count,
            )
        )

    def _explode(self, r: _Rocket) -> None:
        c_main, c_mid, c_core = r.palette
        self.shockwaves.append(
            _Shockwave(
                x=r.x,
                y=r.y,
                radius=6.0,
                max_radius=62.0 + self._rng.random() * 54.0,
                age=0.0,
                life=0.45 + self._rng.random() * 0.18,
                color=c_main,
            )
        )
        base_speed = min(self.w, self.h) * (0.24 + 0.16 * self._rng.random())
        ring_mode = self._rng.random() < 0.35
        for i in range(r.spark_count):
            ang = (i / float(r.spark_count)) * math.tau + (self._rng.random() - 0.5) * 0.16
            if ring_mode and i % 3 == 0:
                spd = base_speed * (0.52 + 0.12 * self._rng.random())
                glow_col = c_mid
            else:
                spd = base_speed * (0.45 + 0.72 * math.sqrt(self._rng.random()))
                glow_col = c_main if (i % 4) else c_mid
            self.sparks.append(
                _Spark(
                    x=r.x,
                    y=r.y,
                    px=r.x,
                    py=r.y,
                    vx=math.cos(ang) * spd + r.vx * 0.2,
                    vy=math.sin(ang) * spd - 18.0,
                    age=0.0,
                    life=1.25 + self._rng.random() * 1.15,
                    drag=1.6 + self._rng.random() * 1.1,
                    gravity=175.0 + self._rng.random() * 65.0,
                    size=1.8 + self._rng.random() * 2.2,
                    color_glow=glow_col,
                    color_core=c_core,
                    twinkle=self._rng.random() * math.tau,
                )
            )

    def step(self, dt: float) -> None:
        dt = max(0.001, min(0.05, float(dt)))
        self.elapsed += dt

        # Launch cadence: heavy start, steady middle, grand finale in last 3 seconds
        if self.elapsed < self.duration_s - 0.8 and self.elapsed >= self._next_launch:
            finale = self.elapsed >= (self.duration_s - 3.2)
            opening = self.elapsed < 4.5
            if finale:
                burst_n = self._rng.randint(2, 3)
                gap = 0.14 + self._rng.random() * 0.12
            elif opening:
                burst_n = self._rng.randint(1, 2)
                gap = 0.20 + self._rng.random() * 0.16
            else:
                burst_n = 1
                gap = 0.40 + self._rng.random() * 0.30
            for _ in range(burst_n):
                self._spawn_rocket()
            self._next_launch = self.elapsed + gap

        # Step rockets
        alive_rockets: list[_Rocket] = []
        for r in self.rockets:
            r.x += r.vx * dt
            r.y += r.vy * dt
            r.vy += 260.0 * dt
            r.trail.append((r.x, r.y))
            if len(r.trail) > 14:
                r.trail.pop(0)
            if r.y <= r.target_y or r.vy >= -25.0:
                self._explode(r)
            else:
                alive_rockets.append(r)
        self.rockets = alive_rockets

        # Step sparks
        alive_sparks: list[_Spark] = []
        for s in self.sparks:
            s.age += dt
            if s.age >= s.life:
                continue
            s.px, s.py = s.x, s.y
            damp = math.exp(-s.drag * dt)
            s.vx *= damp
            s.vy = s.vy * damp + s.gravity * dt
            s.x += s.vx * dt
            s.y += s.vy * dt
            alive_sparks.append(s)
        self.sparks = alive_sparks

        # Step shockwaves
        alive_waves: list[_Shockwave] = []
        for wv in self.shockwaves:
            wv.age += dt
            if wv.age >= wv.life:
                continue
            t = wv.age / wv.life
            wv.radius = wv.max_radius * (1.0 - (1.0 - t) ** 2.2)
            alive_waves.append(wv)
        self.shockwaves = alive_waves


class CelebrationOverlay(QWidget):
    """Fullscreen 60 FPS fireworks & P.A.I. New Year celebration on one screen."""

    def __init__(
        self,
        screen,
        target_year: int,
        duration_s: float = CELEBRATION_SECONDS,
        on_dismiss: Callable[[], None] | None = None,
    ):
        super().__init__(None)
        self._screen = screen
        self._target_year = int(target_year)
        self._duration_s = max(5.0, float(duration_s))
        self._on_dismiss = on_dismiss or (lambda: None)

        geo = screen.geometry()
        self._sim = _FireworkSim(geo.width(), geo.height(), duration_s=self._duration_s)
        self._last_t = None
        self._ring_phase = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setWindowTitle("P.A.I. New Year Celebration")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(geo)

        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.activated.connect(self._on_dismiss)

        self._frame_timer = QTimer(self)
        self._frame_timer.setInterval(16)  # ~60 FPS
        self._frame_timer.timeout.connect(self._on_frame)

    def show_on_screen(self) -> None:
        self.winId()
        wh = self.windowHandle()
        if wh is not None and self._screen is not None:
            try:
                wh.setScreen(self._screen)
            except Exception:
                pass
        geo = self._screen.geometry()
        self.setGeometry(geo)
        self._sim.resize(geo.width(), geo.height())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self._frame_timer.start()

    def _on_frame(self) -> None:
        import time as _t
        now = _t.monotonic()
        dt = 0.016 if self._last_t is None else max(0.004, min(0.05, now - self._last_t))
        self._last_t = now
        self._ring_phase += dt
        self._sim.step(dt)
        self.update()
        if self._sim.elapsed >= self._duration_s:
            self._on_dismiss()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._on_dismiss()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        self._on_dismiss()
        event.accept()

    def closeEvent(self, event) -> None:
        self._frame_timer.stop()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:
        w, h = max(1, self.width()), max(1, self.height())
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 1. Deep radial-gradient night sky
        bg_grad = QRadialGradient(QPointF(w * 0.5, h * 0.45), max(w, h) * 0.72)
        bg_grad.setColorAt(0.0, QColor(10, 22, 48))
        bg_grad.setColorAt(0.55, QColor(5, 10, 24))
        bg_grad.setColorAt(1.0, QColor(2, 4, 10))
        p.fillRect(0, 0, w, h, QBrush(bg_grad))

        # 2. Twinkling starfield
        t_now = self._sim.elapsed
        p.setPen(Qt.PenStyle.NoPen)
        for st in self._sim.stars:
            tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(st.phase + t_now * st.speed))
            p.setBrush(QColor(215, 242, 255, int(190 * tw)))
            r = st.size * (0.75 + 0.35 * tw)
            p.drawEllipse(QPointF(st.nx * w, st.ny * h), r, r)

        # 3. Additive fireworks layer (rockets, shockwaves, glow pass + bright core pass)
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        # Rocket trails & heads
        for r in self._sim.rockets:
            n_tr = len(r.trail)
            if n_tr >= 2:
                for i in range(1, n_tr):
                    f = i / float(n_tr)
                    col = QColor(r.palette[1])
                    col.setAlpha(int(180 * (f * f)))
                    p.setPen(QPen(col, 1.4 + 2.2 * f, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(QPointF(*r.trail[i - 1]), QPointF(*r.trail[i]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawEllipse(QPointF(r.x, r.y), 2.8, 2.8)

        # Expanding shockwave rings
        for wv in self._sim.shockwaves:
            k = 1.0 - (wv.age / wv.life)
            c = QColor(wv.color)
            c.setAlpha(int(155 * (k * k)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(c, 1.4 + 2.6 * k))
            p.drawEllipse(QPointF(wv.x, wv.y), wv.radius, wv.radius)

        # Glow pass + Core pass for sparks
        for s in self._sim.sparks:
            life_left = max(0.0, 1.0 - (s.age / s.life))
            flicker = 0.72 + 0.28 * math.sin(s.age * 24.0 + s.twinkle)
            fade = (life_left ** 1.35) * flicker

            cg = QColor(s.color_glow)
            cg.setAlpha(int(155 * fade))
            p.setPen(QPen(cg, s.size * 3.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s.px, s.py), QPointF(s.x, s.y))

            cc = QColor(s.color_core)
            cc.setAlpha(int(245 * min(1.0, fade * 1.25)))
            p.setPen(QPen(cc, max(1.0, s.size * 0.95), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s.px, s.py), QPointF(s.x, s.y))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(cc)
            p.drawEllipse(QPointF(s.x, s.y), max(0.9, s.size * 0.65), max(0.9, s.size * 0.65))

        p.restore()

        # 4. Centre Holographic Rings & Celebration Typography (fade-in 1.2s, fade-out last 1.5s)
        in_alpha = min(1.0, self._sim.elapsed / 1.2)
        out_alpha = min(1.0, max(0.0, (self._duration_s - self._sim.elapsed) / 1.5))
        master_alpha = max(0.0, min(in_alpha, out_alpha))
        if master_alpha <= 0.01:
            p.end()
            return

        cx, cy = w * 0.5, h * 0.45
        scale = 0.86 + 0.14 * (1.0 - (1.0 - in_alpha) ** 2.2)

        p.save()
        p.translate(cx, cy)
        p.scale(scale, scale)

        # Ambient holographic aura behind centre text
        halo = QRadialGradient(QPointF(0, 0), min(w, h) * 0.34)
        halo.setColorAt(0.0, QColor(0, 229, 255, int(65 * master_alpha)))
        halo.setColorAt(0.5, QColor(0, 140, 255, int(22 * master_alpha)))
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.fillRect(QRectF(-min(w, h) * 0.36, -min(w, h) * 0.36, min(w, h) * 0.72, min(w, h) * 0.72), halo)

        # Rotating concentric holographic arcs
        base_r = max(125.0, min(w, h) * 0.22)
        a_cw = (self._ring_phase * 26.0) % 360.0
        a_ccw = (-self._ring_phase * 38.0) % 360.0

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 229, 255, int(95 * master_alpha)), 1.5))
        p.drawEllipse(QPointF(0, 0), base_r, base_r)

        p.setPen(QPen(QColor(0, 229, 255, int(190 * master_alpha)), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        r1 = QRectF(-base_r * 1.12, -base_r * 1.12, base_r * 2.24, base_r * 2.24)
        for seg in (0.0, 90.0, 180.0, 270.0):
            p.drawArc(r1, int((a_cw + seg) * 16), int(46 * 16))

        p.setPen(QPen(QColor(255, 209, 102, int(150 * master_alpha)), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        r2 = QRectF(-base_r * 0.86, -base_r * 0.86, base_r * 1.72, base_r * 1.72)
        for seg in (25.0, 145.0, 265.0):
            p.drawArc(r2, int((a_ccw + seg) * 16), int(68 * 16))

        # Radial tick marks
        p.setPen(QPen(QColor(200, 248, 255, int(125 * master_alpha)), 1.2))
        for i in range(36):
            ang = math.radians(i * 10.0 + a_cw * 0.4)
            r_a = base_r * 1.02
            r_b = base_r * (1.07 if i % 3 == 0 else 1.045)
            p.drawLine(
                QPointF(math.cos(ang) * r_a, math.sin(ang) * r_a),
                QPointF(math.cos(ang) * r_b, math.sin(ang) * r_b),
            )

        # Headline: HAPPY NEW YEAR
        title_pt = max(24, int(min(w, h) * 0.044))
        f_title = QFont("Segoe UI", title_pt, QFont.Weight.Bold)
        f_title.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 7.0)
        p.setFont(f_title)
        title_rect = QRectF(-w * 0.46, -title_pt * 2.15, w * 0.92, title_pt * 1.6)
        for dy, alpha_mul in ((0, 0.25), (2, 0.45)):
            p.setPen(QColor(0, 229, 255, int(255 * alpha_mul * master_alpha)))
            p.drawText(title_rect.translated(0, dy), Qt.AlignmentFlag.AlignCenter, "HAPPY NEW YEAR")
        p.setPen(QColor(244, 252, 255, int(255 * master_alpha)))
        p.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, "HAPPY NEW YEAR")

        # Year (always dynamic, never hardcoded)
        yr_pt = max(40, int(min(w, h) * 0.088))
        f_year = QFont("Consolas", yr_pt, QFont.Weight.Bold)
        f_year.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 10.0)
        p.setFont(f_year)
        yr_rect = QRectF(-w * 0.46, -yr_pt * 0.55, w * 0.92, yr_pt * 1.35)
        yr_txt = str(self._target_year)
        for dx, dy, col in (
            (0, 0, QColor(0, 229, 255, int(90 * master_alpha))),
            (0, 3, QColor(255, 209, 102, int(115 * master_alpha))),
        ):
            p.setPen(col)
            p.drawText(yr_rect.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, yr_txt)
        p.setPen(QColor(255, 240, 195, int(255 * master_alpha)))
        p.drawText(yr_rect, Qt.AlignmentFlag.AlignCenter, yr_txt)

        # Rotating wishes below headline (changes every 5 seconds)
        if WISHES:
            slot = int(self._sim.elapsed // 5.0)
            wish_t = self._sim.elapsed - slot * 5.0
            w_in = min(1.0, wish_t / 0.55)
            w_out = min(1.0, max(0.0, (5.0 - wish_t) / 0.45))
            w_alpha = master_alpha * min(w_in, w_out)
            wish_text = _format_wish(WISHES[slot % len(WISHES)])
            wish_pt = max(13, int(min(w, h) * 0.019))
            f_wish = QFont("Segoe UI", wish_pt, QFont.Weight.Medium)
            p.setFont(f_wish)
            wish_rect = QRectF(-w * 0.42, yr_pt * 0.95, w * 0.84, wish_pt * 2.6)
            p.setPen(QColor(0, 229, 255, int(75 * w_alpha)))
            p.drawText(wish_rect.translated(0, 1), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, wish_text)
            p.setPen(QColor(214, 246, 255, int(245 * w_alpha)))
            p.drawText(wish_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, wish_text)

        p.restore()

        # 5. Subtle HUD footer
        f_foot = QFont("Consolas", 10, QFont.Weight.Bold)
        f_foot.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.4)
        p.setFont(f_foot)
        p.setPen(QColor(0, 229, 255, int(175 * master_alpha)))
        p.drawText(
            QRectF(0, h - 42, w, 24),
            Qt.AlignmentFlag.AlignCenter,
            "— P.A.I. PROTOCOL · ESC TO CLOSE —",
        )
        p.end()


# ── Local Time Watcher & Lifecycle Controller ─────────────────────────────────
class NewYearWatcher(QObject):
    """QObject checking local clock every 200 ms to run countdown & New Year show."""

    def __init__(
        self,
        app: QApplication,
        *,
        marker_path: Path | None = None,
        now_fn: Callable[[], datetime] | None = None,
        persist_marker: bool = True,
        on_all_finished: Callable[[], None] | None = None,
        countdown_seconds: int = COUNTDOWN_START_SECONDS,
        celebration_seconds: int = CELEBRATION_SECONDS,
    ):
        super().__init__(app)
        self._app = app
        self._marker_path = marker_path or _MARKER_PATH
        self._now_fn = now_fn or datetime.now
        self._persist_marker = bool(persist_marker)
        self._on_all_finished = on_all_finished
        self._countdown_seconds = max(1, int(countdown_seconds))
        self._celebration_seconds = max(5, int(celebration_seconds))

        self._countdown_win: CountdownWidget | None = None
        self._overlays: list[CelebrationOverlay] = []
        self._celebration_active = False
        self._celebrated_year_in_proc: int | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @property
    def celebration_active(self) -> bool:
        return self._celebration_active

    @property
    def countdown_active(self) -> bool:
        return self._countdown_win is not None

    def stop(self) -> None:
        self._timer.stop()
        self._close_countdown()
        self.dismiss_celebration()

    def _close_countdown(self) -> None:
        win = self._countdown_win
        self._countdown_win = None
        if win is not None:
            try:
                win.close()
                win.deleteLater()
            except Exception:
                pass

    def _show_or_update_countdown(self, target_year: int, remaining: float, now: datetime) -> None:
        if self._countdown_win is None:
            self._countdown_win = CountdownWidget(
                target_year=target_year,
                total_seconds=self._countdown_seconds,
            )
            self._countdown_win.show()
        self._countdown_win.update_clock(remaining, now)

    def launch_celebration(self, target_year: int, *, record_marker: bool = True) -> None:
        if self._celebration_active:
            return
        self._close_countdown()
        self._celebration_active = True
        self._celebrated_year_in_proc = int(target_year)
        if record_marker and self._persist_marker:
            _write_done_year(int(target_year), self._marker_path)

        screens = list(QApplication.screens() or [])
        if not screens:
            pri = QApplication.primaryScreen()
            if pri is not None:
                screens = [pri]

        overlays: list[CelebrationOverlay] = []
        for scr in screens:
            ov = CelebrationOverlay(
                scr,
                target_year=target_year,
                duration_s=float(self._celebration_seconds),
                on_dismiss=self.dismiss_celebration,
            )
            overlays.append(ov)
        self._overlays = overlays
        for ov in overlays:
            ov.show_on_screen()

    def dismiss_celebration(self) -> None:
        overlays = self._overlays
        self._overlays = []
        was_active = self._celebration_active
        self._celebration_active = False
        for ov in overlays:
            try:
                ov.close()
                ov.deleteLater()
            except Exception:
                pass
        if was_active and self._on_all_finished is not None:
            self._on_all_finished()

    def _tick(self) -> None:
        now = self._now_fn()

        # 1. Final countdown on 31 December (default: 23:59:00 -> 00:00:00)
        if now.month == 12 and now.day == 31:
            next_year = now.year + 1
            midnight = datetime(next_year, 1, 1, 0, 0, 0)
            rem = (midnight - now).total_seconds()
            already_done = (
                self._celebrated_year_in_proc == next_year
                or (self._persist_marker and _read_done_year(self._marker_path) == next_year)
            )
            if not already_done and not self._celebration_active and 0.0 < rem <= self._countdown_seconds:
                self._show_or_update_countdown(next_year, rem, now)
            elif rem > self._countdown_seconds and self._countdown_win is not None:
                self._close_countdown()
            return

        # 2. New Year midnight arrival (or late startup within first 45s of 1 January)
        if now.month == 1 and now.day == 1:
            year = now.year
            midnight = datetime(year, 1, 1, 0, 0, 0)
            elapsed = (now - midnight).total_seconds()
            already_done = (
                self._celebrated_year_in_proc == year
                or (self._persist_marker and _read_done_year(self._marker_path) == year)
            )
            if not already_done and not self._celebration_active and 0.0 <= elapsed <= LATE_START_WINDOW_SECONDS:
                self.launch_celebration(year, record_marker=True)
            elif self._countdown_win is not None:
                self._close_countdown()


def install_new_year_celebration(app: QApplication) -> NewYearWatcher:
    """Attach the New Year watcher to *app*; caller keeps returned reference alive."""
    return NewYearWatcher(app)


# ── Standalone CLI Verification ───────────────────────────────────────────────
def _run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P.A.I. Holographic New Year Celebration")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--test", action="store_true", help="Run 10-second countdown, then full 30s celebration")
    group.add_argument("--celebrate", action="store_true", help="Launch fullscreen celebration immediately")
    args = parser.parse_args(argv)

    app = QApplication.instance() or QApplication(sys.argv)

    if args.celebrate:
        target_year = _target_year_for_moment(datetime.now())
        watcher = NewYearWatcher(
            app,
            persist_marker=False,
            on_all_finished=app.quit,
        )
        watcher.launch_celebration(target_year, record_marker=False)
        return app.exec()

    # --test: simulate the final 10 seconds leading into New Year midnight
    real_start = datetime.now()
    test_target_year = _target_year_for_moment(real_start)
    sim_start_midnight = datetime(test_target_year, 1, 1, 0, 0, 0) - timedelta(seconds=10)

    def _sim_now() -> datetime:
        return sim_start_midnight + (datetime.now() - real_start)

    watcher = NewYearWatcher(
        app,
        now_fn=_sim_now,
        persist_marker=False,
        on_all_finished=app.quit,
        countdown_seconds=10,
        celebration_seconds=CELEBRATION_SECONDS,
    )
    watcher._tick()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(_run_cli())
