"""Stark Industries Mark-series holographic widgets for PAI's HUD.

All widgets read active accent colours via ``palette_fn`` so custom hue themes
and Cybernetic Crimson Dev Mode re-theme cleanly in real time.
"""
from __future__ import annotations

import calendar
import collections
import math
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np
from PyQt6.QtCore import (
    QEasingCurve,
    QLineF,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    QSizeF,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

try:
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PyQt6.QtMultimediaWidgets import QGraphicsVideoItem
    _HAVE_MEDIA = True
except Exception:
    QGraphicsVideoItem = None
    _HAVE_MEDIA = False

_FONT_UI = "Bahnschrift"
_FONT_MONO = "Consolas"
_STARK_GOLD = "#ffb347"


def _rgba(hex_col: str, alpha: int) -> QColor:
    c = QColor(hex_col)
    if not c.isValid():
        c = QColor("#00d4ff")
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def _default_palette() -> dict[str, str]:
    return {
        "PRI": "#00d4ff",
        "PRI_DIM": "#007a99",
        "PRI_GHO": "#003044",
        "DARK": "#020a14",
        "PANEL": "#041322",
        "PANEL2": "#061b2e",
        "BORDER": "#0a3f56",
        "BORDER_B": "#009dc8",
        "GREEN": "#00ff9d",
        "RED": "#ff3355",
        "ACC": _STARK_GOLD,
        "ACC2": "#ffc266",
        "TEXT": "#d4f2ff",
        "TEXT_MED": "#6ebcd8",
        "TEXT_DIM": "#3a748e",
        "WHITE": "#f0fbff",
    }


def _full_pal(fn: Callable[[], dict[str, str]] | None) -> dict[str, str]:
    base = _default_palette()
    if fn is not None:
        try:
            d = fn()
            if isinstance(d, dict):
                base.update(d)
        except Exception:
            pass
    return base


def _chamfer_path(r: QRectF, c_tl: float = 14.0, c_br: float = 14.0,
                  c_tr: float = 4.0, c_bl: float = 4.0) -> QPainterPath:
    p = QPainterPath()
    p.moveTo(r.left() + c_tl, r.top())
    p.lineTo(r.right() - c_tr, r.top())
    p.lineTo(r.right(), r.top() + c_tr)
    p.lineTo(r.right(), r.bottom() - c_br)
    p.lineTo(r.right() - c_br, r.bottom())
    p.lineTo(r.left() + c_bl, r.bottom())
    p.lineTo(r.left(), r.bottom() - c_bl)
    p.lineTo(r.left(), r.top() + c_tl)
    p.closeSubpath()
    return p


# ── Stark Optical Telemetry Frame (Base Class) ───────────────────────────────

class HoloFloatWidget(QWidget):
    """Frameless Stark holographic panel with chamfered brackets, index tag & pop-out."""

    popout_changed = pyqtSignal(bool)

    def __init__(
        self,
        title: str,
        palette_fn: Callable[[], dict[str, str]] | None = None,
        parent: QWidget | None = None,
        closable: bool = True,
        resizable: bool = False,
        code_tag: str = "SYS.00",
    ):
        super().__init__(parent)
        self._title = title
        self._code_tag = code_tag
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._drag_offset: QPoint | None = None
        self._resize_origin: QPoint | None = None
        self._resize_start: QSize | None = None
        self._collapsed = False
        self._popped_out = False
        self._home_parent = parent
        self._resizable = resizable
        self._min_resize = QSize(230, 150)
        self._expanded_h = 0

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(12, 8, 12, 11)
        self._root.setSpacing(6)

        self._hdr = QWidget(self)
        self._hdr.setFixedHeight(22)
        self._hdr.setCursor(Qt.CursorShape.OpenHandCursor)
        hl = QHBoxLayout(self._hdr)
        hl.setContentsMargins(4, 0, 0, 0)
        hl.setSpacing(5)

        self._tag_lbl = QLabel(code_tag)
        self._tag_lbl.setFont(QFont(_FONT_MONO, 6, QFont.Weight.Bold))
        self._tag_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hl.addWidget(self._tag_lbl)

        self._title_lbl = QLabel(f"// {title}")
        self._title_lbl.setFont(QFont(_FONT_UI, 8, QFont.Weight.Bold))
        self._title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hl.addWidget(self._title_lbl, 1)

        def _mini_btn(txt: str, tip: str) -> QPushButton:
            b = QPushButton(txt, self._hdr)
            b.setFixedSize(17, 17)
            b.setFont(QFont(_FONT_MONO, 8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(tip)
            b.setStyleSheet(
                "QPushButton { background: transparent; color: #7ac8e0; border: none; }"
                "QPushButton:hover { color: #ffffff; }"
            )
            return b

        self._pin_btn = _mini_btn("+", "Pop out / dock floating holographic widget")
        self._pin_btn.setText("↗")
        self._pin_btn.clicked.connect(self.toggle_popout)
        hl.addWidget(self._pin_btn)

        self._fold_btn = _mini_btn("–", "Collapse / expand widget")
        self._fold_btn.clicked.connect(self.toggle_collapse)
        hl.addWidget(self._fold_btn)

        self._close_btn = _mini_btn("×", "Hide widget")
        self._close_btn.clicked.connect(self.hide)
        if not closable:
            self._close_btn.hide()
        hl.addWidget(self._close_btn)

        self._root.addWidget(self._hdr)

        self._body = QWidget(self)
        self._body.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(6)
        self._root.addWidget(self._body, 1)

        self.refresh_theme()

    def body_layout(self) -> QVBoxLayout:
        return self._body_lay

    def anchor_point_towards(self, target: QPointF) -> QPointF:
        """Edge anchor on this widget facing ``target`` (for dynamic Stark tether lines)."""
        g = self.geometry()
        cx, cy = g.center().x(), g.center().y()
        if cx < target.x():
            return QPointF(g.right(), g.top() + min(g.height() * 0.48, 88.0))
        return QPointF(g.left(), g.top() + min(g.height() * 0.48, 88.0))

    def refresh_theme(self) -> None:
        p = self._pal_fn()
        self._tag_lbl.setStyleSheet(
            f"color: {_STARK_GOLD}; background: transparent; letter-spacing: 1px;"
        )
        self._title_lbl.setStyleSheet(
            f"color: {p['WHITE']}; background: transparent; letter-spacing: 1.5px;"
        )
        self.update()

    def toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        if self._collapsed:
            self._expanded_h = self.height()
            self._body.hide()
            self._fold_btn.setText("+")
            self.setFixedHeight(38)
        else:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self._body.show()
            self._fold_btn.setText("–")
            if self._expanded_h > 44:
                self.resize(self.width(), self._expanded_h)
            else:
                self.adjustSize()
        self.update()

    def toggle_popout(self) -> None:
        if not self._popped_out:
            global_pos = self.mapToGlobal(QPoint(0, 0))
            self._popped_out = True
            self.setParent(None)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.move(global_pos)
            self.show()
            self.raise_()
            self._pin_btn.setText("↙")
        else:
            self._popped_out = False
            if self._home_parent is not None:
                local_pos = self._home_parent.mapFromGlobal(self.pos())
                self.setParent(self._home_parent)
                self.setWindowFlags(Qt.WindowType.Widget)
                self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                self._clamp_move(local_pos)
                self.show()
                self.raise_()
            self._pin_btn.setText("↗")
        self.popout_changed.emit(self._popped_out)

    def _clamp_move(self, pos: QPoint) -> None:
        par = self.parentWidget()
        if par is None:
            self.move(pos)
            return
        max_x = max(0, par.width() - self.width())
        max_y = max(58, par.height() - self.height())
        self.move(max(0, min(max_x, pos.x())), max(58, min(max_y, pos.y())))

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            pt = e.position().toPoint()
            if self._resizable and pt.x() >= self.width() - 18 and pt.y() >= self.height() - 18:
                self._resize_origin = e.globalPosition().toPoint()
                self._resize_start = self.size()
                e.accept()
                return
            if pt.y() <= 32:
                self._drag_offset = e.globalPosition().toPoint() - self.pos()
                self._hdr.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.raise_()
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._resize_origin is not None and self._resize_start is not None:
            delta = e.globalPosition().toPoint() - self._resize_origin
            nw = max(self._min_resize.width(), self._resize_start.width() + delta.x())
            nh = max(self._min_resize.height(), self._resize_start.height() + delta.y())
            self.resize(nw, nh)
            e.accept()
            return
        if self._drag_offset is not None:
            target = e.globalPosition().toPoint() - self._drag_offset
            if self._popped_out:
                self.move(target)
            else:
                self._clamp_move(target)
            if self.parentWidget() is not None:
                self.parentWidget().update()
            e.accept()
            return
        if self._resizable:
            pt = e.position().toPoint()
            if pt.x() >= self.width() - 18 and pt.y() >= self.height() - 18:
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._drag_offset = None
        self._resize_origin = None
        self._resize_start = None
        self._hdr.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        outer = _chamfer_path(r, 14.0, 14.0, 4.0, 4.0)

        # Translucent diagonal Stark glass sheen
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0.0, _rgba(p["PANEL2"], 136))
        grad.setColorAt(0.45, _rgba(p["DARK"], 96))
        grad.setColorAt(1.0, _rgba(p["PANEL"], 142))
        pt.fillPath(outer, grad)

        # Subtle sheen reflection stripe near top-left
        pt.save()
        pt.setClipPath(outer)
        sheen = QLinearGradient(r.left(), r.top(), r.left() + r.width() * 0.55, r.top() + 90)
        sheen.setColorAt(0.0, _rgba(p["WHITE"], 22))
        sheen.setColorAt(1.0, _rgba(p["WHITE"], 0))
        pt.fillRect(r, sheen)
        # Hairline horizontal telemetry grain
        pt.setPen(QPen(_rgba(p["PRI"], 9), 1))
        y = r.top() + 6
        while y < r.bottom():
            pt.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            y += 7
        pt.restore()

        # Soft outer bloom + crisp double optical hairline
        pt.setPen(QPen(_rgba(p["PRI"], 36), 3.6))
        pt.drawPath(outer)
        pt.setPen(QPen(_rgba(p["PRI"], 135), 0.9))
        pt.drawPath(outer)

        inner_r = r.adjusted(4.0, 4.0, -4.0, -4.0)
        pt.setPen(QPen(_rgba(p["PRI"], 32), 0.6))
        pt.drawPath(_chamfer_path(inner_r, 11.0, 11.0, 2.0, 2.0))

        # Precision illuminated corner brackets + gold micro-tick
        pt.setPen(QPen(_rgba(p["PRI"], 235), 2.1))
        pt.drawLine(QPointF(r.left(), r.top() + 14), QPointF(r.left() + 14, r.top()))
        pt.drawLine(QPointF(r.left() + 14, r.top()), QPointF(r.left() + 48, r.top()))
        pt.drawLine(QPointF(r.right() - 48, r.bottom()), QPointF(r.right() - 14, r.bottom()))
        pt.drawLine(QPointF(r.right() - 14, r.bottom()), QPointF(r.right(), r.bottom() - 14))

        pt.setPen(QPen(_rgba(_STARK_GOLD, 210), 2.0))
        pt.drawLine(QPointF(r.left() + 52, r.top()), QPointF(r.left() + 62, r.top()))
        pt.drawLine(QPointF(r.right() - 62, r.bottom()), QPointF(r.right() - 52, r.bottom()))

        # Header optical rule
        hdr_y = r.top() + 28.0
        pt.setPen(QPen(_rgba(p["PRI"], 90), 0.8))
        pt.drawLine(QPointF(r.left() + 10, hdr_y), QPointF(r.right() - 10, hdr_y))
        pt.setBrush(_rgba(p["PRI"], 210))
        pt.setPen(Qt.PenStyle.NoPen)
        pt.drawEllipse(QPointF(r.left() + 10, hdr_y), 1.8, 1.8)

        if self._resizable and not self._collapsed:
            gp = QPen(_rgba(p["PRI"], 165), 1.2)
            pt.setPen(gp)
            for off in (6, 10):
                pt.drawLine(
                    QPointF(r.right() - off, r.bottom() - 2),
                    QPointF(r.right() - 2, r.bottom() - off),
                )


# ── Stark Circular Segmented Arc Gauge + Live Sparkline ──────────────────────

class StarkArcGauge(QWidget):
    """Precision 270° radial arc dial replacing clunky horizontal bars."""

    def __init__(self, label: str, accent_hex: str | None = None,
                 palette_fn=None, parent=None, size: int = 78):
        super().__init__(parent)
        self._label = label.upper()
        self._accent = accent_hex
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._pct = 0.0
        self._target_pct = 0.0
        self._value_txt = "--"
        self.setFixedSize(size, size)
        self._bg_cache: QPixmap | None = None
        self._bg_key: tuple | None = None

        self._tmr = QTimer(self)
        self._tmr.setInterval(33)
        self._tmr.timeout.connect(self._smooth)

    def set_value(self, pct: float, text: str) -> None:
        self._target_pct = max(0.0, min(100.0, float(pct)))
        self._value_txt = str(text)
        if abs(self._target_pct - self._pct) > 0.25:
            if not self._tmr.isActive():
                self._tmr.start()
        else:
            self._pct = self._target_pct
        if self.isVisible():
            self.update()

    def _smooth(self) -> None:
        diff = self._target_pct - self._pct
        if abs(diff) > 0.25:
            self._pct += diff * 0.26
            if self.isVisible():
                self.update()
        else:
            self._pct = self._target_pct
            self._tmr.stop()
            if self.isVisible():
                self.update()

    def _get_bg(self, pri_col: str, col: str) -> QPixmap:
        key = (self.width(), self.height(), pri_col)
        if self._bg_cache is not None and self._bg_key == key:
            return self._bg_cache
        pm = QPixmap(max(1, self.width()), max(1, self.height()))
        pm.fill(Qt.GlobalColor.transparent)
        bp = QPainter(pm)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() * 0.5, self.height() * 0.50
        r = min(self.width(), self.height()) * 0.37

        bp.setPen(QPen(_rgba(pri_col, 55), 1.0))
        ticks = []
        for i in range(19):
            ang = math.radians(135.0 + i * 15.0)
            r0 = r + 5.0
            r1 = r + (8.2 if i % 3 == 0 else 6.6)
            ticks.append(QLineF(cx + math.cos(ang) * r0, cy + math.sin(ang) * r0,
                                cx + math.cos(ang) * r1, cy + math.sin(ang) * r1))
        bp.drawLines(ticks)

        arc_rect = QRectF(cx - r, cy - r, r * 2, r * 2)
        bp.setPen(QPen(_rgba(pri_col, 42), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        bp.drawArc(arc_rect, 225 * 16, -270 * 16)
        bp.setPen(QPen(_rgba(pri_col, 48), 0.7))
        bp.drawEllipse(QPointF(cx, cy), r - 5.5, r - 5.5)
        bp.end()
        self._bg_cache = pm
        self._bg_key = key
        return pm

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        col = self._accent or p["PRI"]
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pt.drawPixmap(0, 0, self._get_bg(p["PRI"], col))
        cx, cy = self.width() * 0.5, self.height() * 0.50
        r = min(self.width(), self.height()) * 0.37
        arc_rect = QRectF(cx - r, cy - r, r * 2, r * 2)

        # Active glowing sweep arc
        span = int(round(-270.0 * 16.0 * (self._pct / 100.0)))
        if abs(span) > 0:
            pt.setPen(QPen(_rgba(col, 68), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            pt.drawArc(arc_rect, 225 * 16, span)
            pt.setPen(QPen(_rgba(col, 245), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            pt.drawArc(arc_rect, 225 * 16, span)

        # Centered numeric value
        pt.setPen(QColor(p["WHITE"]))
        pt.setFont(QFont(_FONT_UI, 9 if len(self._value_txt) <= 5 else 7, QFont.Weight.Bold))
        pt.drawText(QRectF(cx - r, cy - 11, r * 2, 18), Qt.AlignmentFlag.AlignCenter, self._value_txt)

        # Tracked label beneath
        pt.setPen(_rgba(col, 220))
        pt.setFont(QFont(_FONT_MONO, 6, QFont.Weight.Bold))
        pt.drawText(QRectF(cx - r, cy + r * 0.42, r * 2, 14), Qt.AlignmentFlag.AlignCenter, self._label)


class StarkSparkline(QWidget):
    """Live dual-channel CPU/MEM telemetry oscilloscope trace."""

    def __init__(self, palette_fn=None, parent=None):
        super().__init__(parent)
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._cpu_hist: collections.deque[float] = collections.deque([0.0] * 36, maxlen=36)
        self._mem_hist: collections.deque[float] = collections.deque([0.0] * 36, maxlen=36)
        self.setFixedHeight(44)

    def push(self, cpu: float, mem: float) -> None:
        self._cpu_hist.append(max(0.0, min(100.0, float(cpu))))
        self._mem_hist.append(max(0.0, min(100.0, float(mem))))
        self.update()

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        W, H = float(self.width()), float(self.height())

        # Fine grid hairlines
        pt.setPen(QPen(_rgba(p["PRI"], 26), 0.7))
        for fy in (0.25, 0.5, 0.75):
            pt.drawLine(QPointF(0, H * fy), QPointF(W, H * fy))
        for fx in range(0, int(W), 28):
            pt.drawLine(QPointF(fx, 0), QPointF(fx, H))

        def _draw_trace(vals, col_hex: str, fill_alpha: int) -> None:
            pts = [
                QPointF(i / max(1, len(vals) - 1) * W, H - 3 - (v / 100.0) * (H - 8))
                for i, v in enumerate(vals)
            ]
            if len(pts) < 2:
                return
            path = QPainterPath(pts[0])
            for qp in pts[1:]:
                path.lineTo(qp)
            fill = QPainterPath(path)
            fill.lineTo(QPointF(W, H))
            fill.lineTo(QPointF(0, H))
            fill.closeSubpath()
            pt.fillPath(fill, _rgba(col_hex, fill_alpha))
            pt.setPen(QPen(_rgba(col_hex, 215), 1.3))
            pt.drawPath(path)
            pt.setBrush(QColor(col_hex))
            pt.setPen(Qt.PenStyle.NoPen)
            pt.drawEllipse(pts[-1], 2.2, 2.2)

        _draw_trace(list(self._mem_hist), _STARK_GOLD, 22)
        _draw_trace(list(self._cpu_hist), p["PRI"], 34)


class HoloSysMonitorWidget(HoloFloatWidget):
    """Stark radial arc telemetry panel (SYS.01 // TELEMETRY)."""

    def __init__(self, bars: list[QWidget], info_panel: QWidget,
                 palette_fn=None, parent=None):
        super().__init__("TELEMETRY", palette_fn=palette_fn, parent=parent,
                         closable=False, code_tag="SYS.01")
        self.setFixedWidth(262)
        bl = self.body_layout()

        # Expects 5 MetricBar-compatible objects replaced visually by StarkArcGauges
        self._gauges = bars
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        if len(bars) >= 5:
            grid.addWidget(bars[0], 0, 0, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(bars[1], 0, 1, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(bars[2], 0, 2, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(bars[3], 1, 0, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(bars[4], 1, 1, Qt.AlignmentFlag.AlignCenter)
            meta_box = QVBoxLayout()
            meta_box.setContentsMargins(4, 0, 0, 0)
            meta_box.addStretch()
            meta_box.addWidget(info_panel)
            meta_box.addStretch()
            grid.addLayout(meta_box, 1, 2)
        else:
            for i, b in enumerate(bars):
                grid.addWidget(b, i // 3, i % 3)
            bl.addWidget(info_panel)
        bl.addLayout(grid)

        self._spark_lbl = QLabel("TRACE  ·  CYAN CPU  /  GOLD MEM")
        self._spark_lbl.setFont(QFont(_FONT_MONO, 6, QFont.Weight.Bold))
        self._spark_lbl.setStyleSheet("color: #6ebcd8; background: transparent;")
        bl.addWidget(self._spark_lbl)

        self.sparkline = StarkSparkline(palette_fn=palette_fn, parent=self)
        bl.addWidget(self.sparkline)
        self.adjustSize()


class HoloActivityLogWidget(HoloFloatWidget):
    """Stark streaming telemetry log console (LOG.03 // STREAM)."""

    def __init__(self, log_widget: QWidget, palette_fn=None, parent=None):
        super().__init__("STREAM", palette_fn=palette_fn, parent=parent,
                         closable=False, resizable=True, code_tag="LOG.03")
        self._min_resize = QSize(230, 150)
        log_widget.setStyleSheet(
            "QTextEdit { background: transparent; border: none; color: #c8f0ff; }"
        )
        self.body_layout().addWidget(log_widget, 1)
        self.resize(268, 252)


class HoloFileDropWidget(HoloFloatWidget):
    """Stark uplink file drop pad (IO.04 // UPLINK)."""

    def __init__(self, drop_zone: QWidget, hint_lbl: QWidget, palette_fn=None, parent=None):
        super().__init__("UPLINK", palette_fn=palette_fn, parent=parent,
                         closable=False, code_tag="IO.04")
        self.setFixedWidth(292)
        self.body_layout().addWidget(drop_zone)
        self.body_layout().addWidget(hint_lbl)
        self.adjustSize()


# ── 3D Rotating World Globe + Clock + Calendar + Location + Temp ────────────

_LAND_BOXES: tuple[tuple[float, float, float, float], ...] = (
    (-165, 58, -135, 70), (-140, 48, -95, 62), (-125, 32, -80, 49),
    (-112, 16, -86, 32), (-90, 9, -78, 17), (-55, 60, -22, 80),
    (-79, -12, -48, 11), (-72, -32, -38, -10), (-74, -54, -56, -32),
    (-10, 36, 35, 60), (5, 58, 30, 70),
    (-17, 10, 38, 35), (8, -12, 42, 12), (14, -34, 34, -12),
    (28, 38, 95, 70), (35, 16, 75, 42), (72, 8, 122, 40),
    (95, 40, 165, 70), (100, -8, 130, 18), (130, 30, 146, 46),
    (114, -38, 153, -12), (166, -46, 178, -35),
)


def _sample_globe_points() -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for lon0, lat0, lon1, lat1 in _LAND_BOXES:
        lat = lat0
        while lat <= lat1:
            cos_l = max(0.28, math.cos(math.radians(lat)))
            step_lon = 7.0 / cos_l
            lon = lon0
            while lon <= lon1:
                h = math.sin(lon * 0.17 + lat * 0.23) * math.cos(lat * 0.19 - lon * 0.11)
                if h > -0.35:
                    pts.append((math.radians(lon), math.radians(lat)))
                lon += step_lon
            lat += 5.5
    return pts


_GLOBE_DOTS = _sample_globe_points()


class _HoloGlobe3D(QWidget):
    """Rotating 3D Stark holographic globe with orbiting satellite & live GPS reticle."""

    def __init__(self, palette_fn=None, parent=None):
        super().__init__(parent)
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._yaw = 0.0
        self._sat_ang = 0.0
        self._lat = 22.57
        self._lon = 88.36
        self._has_fix = False
        self.setFixedSize(118, 118)
        self._sphere_cache: QPixmap | None = None
        self._sphere_key: tuple | None = None

        # Precompute unit-sphere NumPy arrays once (zero per-frame math trig loops)
        self._dots_xyz = np.array([
            [math.cos(la) * math.sin(lo), -math.sin(la), math.cos(la) * math.cos(lo)]
            for lo, la in _GLOBE_DOTS
        ], dtype=np.float64)

        grat_rings: list[np.ndarray] = []
        for lat_d in (-60, -30, 0, 30, 60):
            la = math.radians(lat_d)
            lons = np.radians(np.arange(-180, 185, 12, dtype=np.float64))
            grat_rings.append(np.stack([
                np.cos(la) * np.sin(lons), np.full_like(lons, -math.sin(la)), np.cos(la) * np.cos(lons)
            ], axis=1))
        for lon_d in range(-180, 180, 30):
            lo = math.radians(lon_d)
            lats = np.radians(np.arange(-80, 85, 10, dtype=np.float64))
            grat_rings.append(np.stack([
                np.cos(lats) * math.sin(lo), -np.sin(lats), np.cos(lats) * math.cos(lo)
            ], axis=1))
        self._grat_rings = grat_rings
        self._tilt_c = math.cos(math.radians(21.0))
        self._tilt_s = math.sin(math.radians(21.0))

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._tick)
        self._tmr.start(33)

    def set_coords(self, lat: float, lon: float) -> None:
        self._lat = float(lat)
        self._lon = float(lon)
        self._has_fix = True
        self.update()

    def _tick(self) -> None:
        self._yaw += 0.022
        self._sat_ang += 0.052
        if self.isVisible():
            self.update()

    def _proj(self, lon_r: float, lat_r: float, cx: float, cy: float, R: float):
        x0 = math.cos(lat_r) * math.sin(lon_r + self._yaw)
        y0 = -math.sin(lat_r)
        z0 = math.cos(lat_r) * math.cos(lon_r + self._yaw)
        y1 = y0 * self._tilt_c - z0 * self._tilt_s
        z1 = y0 * self._tilt_s + z0 * self._tilt_c
        return cx + x0 * R, cy + y1 * R, z1

    def _get_sphere_bg(self, pri_col: str, dark_col: str) -> QPixmap:
        key = (self.width(), self.height(), pri_col, dark_col)
        if self._sphere_cache is not None and self._sphere_key == key:
            return self._sphere_cache
        pm = QPixmap(max(1, self.width()), max(1, self.height()))
        pm.fill(Qt.GlobalColor.transparent)
        bp = QPainter(pm)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() * 0.5, self.height() * 0.5
        R = min(cx, cy) - 14.0

        halo = QRadialGradient(cx, cy, R + 12.0)
        halo.setColorAt(0.70, _rgba(pri_col, 28))
        halo.setColorAt(0.90, _rgba(pri_col, 54))
        halo.setColorAt(1.0, _rgba(pri_col, 0))
        bp.setBrush(halo)
        bp.setPen(Qt.PenStyle.NoPen)
        bp.drawEllipse(QPointF(cx, cy), R + 12.0, R + 12.0)

        bp.setBrush(Qt.BrushStyle.NoBrush)
        bp.setPen(QPen(_rgba(pri_col, 55), 0.7))
        bp.drawEllipse(QPointF(cx, cy), R + 8.0, R + 8.0)

        core = QRadialGradient(cx - R * 0.25, cy - R * 0.28, R * 1.15)
        core.setColorAt(0.0, _rgba(pri_col, 42))
        core.setColorAt(0.65, _rgba(dark_col, 145))
        core.setColorAt(1.0, _rgba(dark_col, 215))
        bp.setBrush(core)
        bp.setPen(QPen(_rgba(pri_col, 190), 1.2))
        bp.drawEllipse(QPointF(cx, cy), R, R)
        bp.end()
        self._sphere_cache = pm
        self._sphere_key = key
        return pm

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pt.drawPixmap(0, 0, self._get_sphere_bg(p["PRI"], p["DARK"]))
        cx, cy = self.width() * 0.5, self.height() * 0.5
        R = min(cx, cy) - 14.0

        cyw, syw = math.cos(self._yaw), math.sin(self._yaw)
        tc, ts = self._tilt_c, self._tilt_s
        rot = np.array([
            [cyw, 0.0, syw],
            [syw * ts, tc, -cyw * ts],
            [-syw * tc, ts, cyw * tc],
        ], dtype=np.float64)

        # Graticule (batched QLineF drawLines)
        lines: list[QLineF] = []
        for ring in self._grat_rings:
            tr = ring @ rot.T
            xs = (cx + tr[:, 0] * R).tolist()
            ys = (cy + tr[:, 1] * R).tolist()
            zs = tr[:, 2].tolist()
            for i in range(len(zs) - 1):
                if zs[i] >= -0.05 and zs[i + 1] >= -0.05:
                    lines.append(QLineF(xs[i], ys[i], xs[i + 1], ys[i + 1]))
        if lines:
            pt.setPen(QPen(_rgba(p["PRI"], 38), 0.65))
            pt.drawLines(lines)

        # Inclined satellite orbital ring + live moving blip
        pt.save()
        pt.translate(cx, cy)
        pt.rotate(-22.0)
        rx, ry = R + 10.0, R * 0.28
        pt.setBrush(Qt.BrushStyle.NoBrush)
        pt.setPen(QPen(_rgba(_STARK_GOLD, 110), 0.9, Qt.PenStyle.DashLine))
        pt.drawEllipse(QRectF(-rx, -ry, rx * 2, ry * 2))
        sx = math.cos(self._sat_ang) * rx
        sy = math.sin(self._sat_ang) * ry
        pt.setBrush(QColor(_STARK_GOLD))
        pt.setPen(Qt.PenStyle.NoPen)
        pt.drawEllipse(QPointF(sx, sy), 2.3, 2.3)
        pt.restore()

        # Continent dot matrix (vectorized + 4-bucket drawPoints)
        tr_dots = self._dots_xyz @ rot.T
        mask = tr_dots[:, 2] > -0.15
        vis = tr_dots[mask]
        if len(vis) > 0:
            vxs = (cx + vis[:, 0] * R).tolist()
            vys = (cy + vis[:, 1] * R).tolist()
            vzs = vis[:, 2].tolist()
            buckets: list[list[QPointF]] = [[], [], [], []]
            for idx, zv in enumerate(vzs):
                b = min(3, max(0, int(((zv + 0.15) / 1.15) * 4)))
                buckets[b].append(QPointF(vxs[idx], vys[idx]))
            for b, bpts in enumerate(buckets):
                if not bpts:
                    continue
                alpha = 65 + b * 60
                dia = 2.2 + b * 0.35
                pt.setPen(QPen(_rgba(p["PRI"], alpha), dia, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                pt.drawPoints(QPolygonF(bpts))

        # Pulsing live GPS crosshair pin
        px, py, pz = self._proj(math.radians(self._lon), math.radians(self._lat), cx, cy, R)
        pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 5.0)
        if pz >= -0.05:
            pin_col = p["GREEN"] if self._has_fix else _STARK_GOLD
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.setPen(QPen(_rgba(pin_col, int(90 + 130 * pulse)), 1.2))
            rr = 4.0 + 5.5 * pulse
            pt.drawEllipse(QPointF(px, py), rr, rr)
            pt.drawLine(QPointF(px - 8, py), QPointF(px - 3, py))
            pt.drawLine(QPointF(px + 3, py), QPointF(px + 8, py))
            pt.setBrush(QColor(pin_col))
            pt.setPen(Qt.PenStyle.NoPen)
            pt.drawEllipse(QPointF(px, py), 2.4, 2.4)


class HoloWorldClockWidget(HoloFloatWidget):
    """Stark Time / Calendar / 3D Geo-Orbit / Weather widget (ENV.02 // GEO-ORBIT)."""

    _env_sig = pyqtSignal(dict)

    def __init__(self, palette_fn=None, parent=None):
        super().__init__("GEO-ORBIT", palette_fn=palette_fn, parent=parent,
                         closable=False, code_tag="ENV.02")
        self._cal_year = datetime.now().year
        self._cal_month = datetime.now().month
        self._env_sig.connect(self._on_env_update)

        bl = self.body_layout()
        top = QHBoxLayout()
        top.setSpacing(6)
        clk_col = QVBoxLayout()
        clk_col.setSpacing(2)

        t_row = QHBoxLayout()
        t_row.setSpacing(3)
        self._time_lbl = QLabel("00:00")
        self._time_lbl.setFont(QFont(_FONT_UI, 24, QFont.Weight.Bold))
        t_row.addWidget(self._time_lbl)
        self._sec_lbl = QLabel(":00")
        self._sec_lbl.setFont(QFont(_FONT_MONO, 10, QFont.Weight.Bold))
        self._sec_lbl.setAlignment(Qt.AlignmentFlag.AlignBottom)
        t_row.addWidget(self._sec_lbl)
        t_row.addStretch()
        clk_col.addLayout(t_row)

        self._date_lbl = QLabel("")
        self._date_lbl.setFont(QFont(_FONT_MONO, 7))
        clk_col.addWidget(self._date_lbl)

        self._loc_lbl = QLabel("LOCATING...")
        self._loc_lbl.setFont(QFont(_FONT_UI, 8, QFont.Weight.Bold))
        self._loc_lbl.setWordWrap(True)
        clk_col.addWidget(self._loc_lbl)

        self._coord_lbl = QLabel("--.--°N  --.--°E")
        self._coord_lbl.setFont(QFont(_FONT_MONO, 6))
        clk_col.addWidget(self._coord_lbl)

        self._temp_lbl = QLabel("--°C  ·  SYNCING")
        self._temp_lbl.setFont(QFont(_FONT_UI, 8, QFont.Weight.Bold))
        self._temp_lbl.setWordWrap(True)
        clk_col.addWidget(self._temp_lbl)
        clk_col.addStretch()
        top.addLayout(clk_col, 1)

        self._globe = _HoloGlobe3D(palette_fn=palette_fn, parent=self)
        top.addWidget(self._globe)
        bl.addLayout(top)

        # Hairline divider
        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet("background: rgba(0, 212, 255, 65);")
        bl.addWidget(div)

        nav = QHBoxLayout()
        self._prev_m = QPushButton("‹")
        self._prev_m.setFixedSize(20, 18)
        self._prev_m.clicked.connect(lambda: self._shift_month(-1))
        self._month_lbl = QLabel("")
        self._month_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._month_lbl.setFont(QFont(_FONT_UI, 8, QFont.Weight.Bold))
        self._next_m = QPushButton("›")
        self._next_m.setFixedSize(20, 18)
        self._next_m.clicked.connect(lambda: self._shift_month(1))
        for b in (self._prev_m, self._next_m):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet("QPushButton { background: transparent; color: #7ac8e0; border: none; }"
                            "QPushButton:hover { color: #ffffff; }")
        nav.addWidget(self._prev_m)
        nav.addWidget(self._month_lbl, 1)
        nav.addWidget(self._next_m)
        bl.addLayout(nav)

        self._cal_grid = QGridLayout()
        self._cal_grid.setSpacing(2)
        self._cal_cells: list[QLabel] = []
        for c, wd in enumerate(("MO", "TU", "WE", "TH", "FR", "SA", "SU")):
            lbl = QLabel(wd)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFont(QFont(_FONT_MONO, 6, QFont.Weight.Bold))
            lbl.setStyleSheet("color: #6ebcd8; background: transparent;")
            self._cal_grid.addWidget(lbl, 0, c)
        for idx in range(42):
            lbl = QLabel("")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedHeight(17)
            lbl.setFont(QFont(_FONT_MONO, 7))
            self._cal_cells.append(lbl)
            self._cal_grid.addWidget(lbl, 1 + idx // 7, idx % 7)
        bl.addLayout(self._cal_grid)

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick)
        self._clock_tmr.start(1000)

        self._env_tmr = QTimer(self)
        self._env_tmr.timeout.connect(self._fetch_env_async)
        self._env_tmr.start(600_000)

        self.refresh_theme()
        self._tick()
        self._rebuild_calendar()
        self.setFixedWidth(292)
        self.adjustSize()
        self.resize(292, max(314, self.sizeHint().height()))
        self._fetch_env_async()

    def refresh_theme(self) -> None:
        super().refresh_theme()
        if not hasattr(self, "_time_lbl"):
            return
        p = self._pal_fn()
        self._time_lbl.setStyleSheet(f"color: {p['WHITE']}; background: transparent;")
        self._sec_lbl.setStyleSheet(f"color: {_STARK_GOLD}; background: transparent; padding-bottom: 5px;")
        self._date_lbl.setStyleSheet(f"color: {p['TEXT_MED']}; background: transparent;")
        self._loc_lbl.setStyleSheet(f"color: {p['GREEN']}; background: transparent;")
        self._coord_lbl.setStyleSheet(f"color: {p['TEXT_DIM']}; background: transparent;")
        self._temp_lbl.setStyleSheet(f"color: {_STARK_GOLD}; background: transparent;")
        self._month_lbl.setStyleSheet(f"color: {p['PRI']}; background: transparent; letter-spacing: 2px;")
        self._rebuild_calendar()
        self._globe.update()

    def _tick(self) -> None:
        now = datetime.now()
        self._time_lbl.setText(now.strftime("%H:%M"))
        self._sec_lbl.setText(now.strftime(":%S"))
        self._date_lbl.setText(now.strftime("%a %d %b %Y").upper())

    def _shift_month(self, delta: int) -> None:
        m = self._cal_month + delta
        y = self._cal_year
        if m < 1:
            m, y = 12, y - 1
        elif m > 12:
            m, y = 1, y + 1
        self._cal_year, self._cal_month = y, m
        self._rebuild_calendar()

    def _rebuild_calendar(self) -> None:
        p = self._pal_fn()
        today = datetime.now()
        self._month_lbl.setText(f"{calendar.month_name[self._cal_month].upper()} {self._cal_year}")
        weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(self._cal_year, self._cal_month)
        flat = [d for w in weeks for d in w]
        while len(flat) < 42:
            flat.append(0)
        for i, lbl in enumerate(self._cal_cells):
            d = flat[i]
            if d == 0:
                lbl.setText("")
                lbl.setStyleSheet("background: transparent;")
            elif d == today.day and self._cal_month == today.month and self._cal_year == today.year:
                lbl.setText(str(d))
                lbl.setStyleSheet(
                    f"color: {p['WHITE']}; background: rgba(0, 212, 255, 42); "
                    f"border: 1px solid {_STARK_GOLD}; border-radius: 2px; font-weight: bold;"
                )
            else:
                lbl.setText(str(d))
                lbl.setStyleSheet(f"color: {p['TEXT']}; background: transparent;")

    def _fetch_env_async(self) -> None:
        def work():
            payload: dict = {}
            try:
                from actions.location import get_current_location
                loc = get_current_location()
                if isinstance(loc, dict) and loc.get("ok"):
                    payload["lat"] = float(loc["latitude"])
                    payload["lon"] = float(loc["longitude"])
                    place = loc.get("city") or loc.get("locality") or loc.get("region") or ""
                    country = loc.get("country") or ""
                    payload["place"] = ", ".join(x for x in (place, country) if x) or f"{payload['lat']:.2f}, {payload['lon']:.2f}"
                elif isinstance(loc, dict):
                    payload["error"] = str(loc.get("error") or "Location unavailable")
            except Exception as e:
                payload["error"] = str(e)

            if "lat" in payload and "lon" in payload:
                try:
                    from actions.weather_report import _fetch_open_meteo, _describe_wmo
                    wx = _fetch_open_meteo(payload["lat"], payload["lon"])
                    cur = (wx or {}).get("current") or {}
                    if "temperature_2m" in cur:
                        payload["temp"] = f"{cur['temperature_2m']}°C"
                        payload["cond"] = _describe_wmo(cur.get("weather_code"))
                except Exception:
                    pass
            self._env_sig.emit(payload)

        threading.Thread(target=work, daemon=True, name="holo-world-env").start()

    def _on_env_update(self, data: dict) -> None:
        if "lat" in data and "lon" in data:
            lat, lon = data["lat"], data["lon"]
            self._globe.set_coords(lat, lon)
            self._loc_lbl.setText(str(data.get("place") or "CURRENT LOCATION").upper())
            ns = "N" if lat >= 0 else "S"
            ew = "E" if lon >= 0 else "W"
            self._coord_lbl.setText(f"{abs(lat):.2f}°{ns}  {abs(lon):.2f}°{ew}")
            if "temp" in data:
                self._temp_lbl.setText(f"{data['temp']}  //  {str(data.get('cond', '')).upper()}")
            else:
                self._temp_lbl.setText("WX UNAVAILABLE")
        else:
            self._loc_lbl.setText("LOCATION OFFLINE")
            self._temp_lbl.setText("RETRY PENDING")


# ── Mini Arc-Reactor Radial Split Button ─────────────────────────────────────

class HoloRadialButton(QWidget):
    """Stark mini-reactor origin button animating 2 turbine satellite nodes outward."""

    def __init__(
        self,
        origin_icon: str,
        origin_tip: str,
        sat_a: tuple[str, str, Callable[[], None]],
        sat_b: tuple[str, str, Callable[[], None]],
        angles_deg: tuple[float, float] = (-126.0, -48.0),
        radius: float = 72.0,
        palette_fn=None,
        parent=None,
    ):
        super().__init__(parent)
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self._origin_icon = origin_icon
        self._origin_tip = origin_tip
        self._sats = [
            {"icon": sat_a[0], "label": sat_a[1], "cb": sat_a[2], "angle": angles_deg[0], "accent": None},
            {"icon": sat_b[0], "label": sat_b[1], "cb": sat_b[2], "angle": angles_deg[1], "accent": None},
        ]
        self._radius = float(radius)
        self._origin_size = 50.0
        self._sat_size = 44.0
        self._progress = 0.0
        self._open = False
        self._hover_idx = -1
        self._spin = 0.0
        self._press_global: QPoint | None = None
        self._press_pos: QPoint | None = None
        self._dragged = False
        self._user_moved = False

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setToolTip(origin_tip)
        pad = int(self._radius + self._sat_size + 32)
        self.setFixedSize(pad * 2, pad * 2)
        self._center = QPointF(self.width() * 0.5, self.height() * 0.5)

        self._node_cache: dict[tuple, QPixmap] = {}
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(300)
        self._anim.valueChanged.connect(self._on_anim_val)

        self._spin_tmr = QTimer(self)
        self._spin_tmr.timeout.connect(self._tick_spin)
        self._spin_tmr.start(50)

    def _dirty_origin_rect(self) -> QRect:
        r_box = int(self._origin_size * 0.85) + 12
        return QRect(
            int(self._center.x()) - r_box,
            int(self._center.y()) - r_box,
            r_box * 2,
            r_box * 2,
        )

    def _tick_spin(self) -> None:
        self._spin = (self._spin + 2.0) % 360.0
        if self.isVisible():
            if not self._open and self._progress <= 0.005:
                self.update(self._dirty_origin_rect())
            else:
                self.update()

    def set_sat_meta(self, idx: int, icon: str | None = None,
                     label: str | None = None, accent: str | None = None) -> None:
        if 0 <= idx < len(self._sats):
            if icon is not None:
                self._sats[idx]["icon"] = icon
            if label is not None:
                self._sats[idx]["label"] = label
            self._sats[idx]["accent"] = accent
            self.update()

    def set_open(self, opened: bool) -> None:
        if opened == self._open:
            return
        self._open = opened
        self._anim.stop()
        self._anim.setStartValue(self._progress)
        self._anim.setEndValue(1.0 if opened else 0.0)
        self._anim.setEasingCurve(
            QEasingCurve.Type.OutBack if opened else QEasingCurve.Type.InBack
        )
        self._anim.start()

    def _on_anim_val(self, val) -> None:
        self._progress = float(val)
        self.update()

    def _sat_center(self, idx: int) -> QPointF:
        ang = math.radians(self._sats[idx]["angle"])
        d = self._radius * max(0.0, self._progress)
        return QPointF(
            self._center.x() + math.cos(ang) * d,
            self._center.y() + math.sin(ang) * d,
        )

    def _hit_test(self, pos: QPointF) -> int:
        if math.hypot(pos.x() - self._center.x(), pos.y() - self._center.y()) <= self._origin_size * 0.58:
            return 0
        if self._progress > 0.25:
            for i in range(2):
                sc = self._sat_center(i)
                if math.hypot(pos.x() - sc.x(), pos.y() - sc.y()) <= self._sat_size * 0.6:
                    return i + 1
        return -1

    def mouseMoveEvent(self, e) -> None:
        if self._press_global is not None and self._press_pos is not None:
            delta = e.globalPosition().toPoint() - self._press_global
            if not self._dragged and (abs(delta.x()) >= 6 or abs(delta.y()) >= 6):
                self._dragged = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._dragged:
                target = self._press_pos + delta
                self._clamp_move(target)
                self._user_moved = True
                e.accept()
                return
        hit = self._hit_test(e.position())
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit >= 0 else Qt.CursorShape.ArrowCursor)
            self.setToolTip(
                self._origin_tip if hit == 0
                else (self._sats[hit - 1]["label"] if hit in (1, 2) else "")
            )
            self.update()
        super().mouseMoveEvent(e)

    def _clamp_move(self, pos: QPoint) -> None:
        par = self.parentWidget()
        if par is None:
            self.move(pos)
            return
        # Clamp by the 50px origin disc center so you can tuck it right near edges
        cx_off = self.width() // 2
        cy_off = self.height() // 2
        r_pad = 30
        nx = max(r_pad - cx_off, min(par.width() - r_pad - cx_off, pos.x()))
        ny = max(64 + r_pad - cy_off, min(par.height() - r_pad - cy_off, pos.y()))
        self.move(nx, ny)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test(e.position())
            if hit == 0:
                self._press_global = e.globalPosition().toPoint()
                self._press_pos = self.pos()
                self._dragged = False
                self.raise_()
                e.accept()
                return
            if hit in (1, 2):
                cb = self._sats[hit - 1]["cb"]
                self.set_open(False)
                if cb:
                    cb()
                e.accept()
                return
            e.ignore()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if self._press_global is not None:
            was_drag = self._dragged
            self._press_global = None
            self._press_pos = None
            self._dragged = False
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if not was_drag:
                self.set_open(not self._open)
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._progress > 0.02:
            alpha_t = max(0, min(255, int(235 * min(1.0, self._progress))))
            for i in range(2):
                sat = self._sats[i]
                sc = self._sat_center(i)
                col = sat["accent"] or p["PRI"]
                pt.setPen(QPen(_rgba(col, int(alpha_t * 0.72)), 1.2))
                pt.drawLine(self._center, sc)
                self._draw_reactor_node(
                    pt, sc, self._sat_size * 0.5, col, sat["icon"],
                    hovered=(self._hover_idx == i + 1),
                    alpha_scale=min(1.0, max(0.0, self._progress)),
                    caption=sat["label"] if self._progress > 0.72 else "",
                    spin_dir=-1.0 if i == 0 else 1.0,
                )

        self._draw_reactor_node(
            pt, self._center, self._origin_size * 0.5, p["PRI"],
            "close" if self._open else self._origin_icon,
            hovered=(self._hover_idx == 0), alpha_scale=1.0, spin_dir=1.0,
        )

    def _draw_vector_icon(self, pt: QPainter, c: QPointF, r: float, kind: str, color: QColor) -> None:
        pt.save()
        pt.setBrush(Qt.BrushStyle.NoBrush)
        pt.setPen(QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = c.x(), c.y()
        s = r * 0.42
        if kind in ("mic", "audio"):
            pt.drawRoundedRect(QRectF(x - s * 0.38, y - s * 0.95, s * 0.76, s * 1.15), s * 0.36, s * 0.36)
            pt.drawArc(QRectF(x - s * 0.72, y - s * 0.4, s * 1.44, s * 1.1), 180 * 16, 180 * 16)
            pt.drawLine(QPointF(x, y + s * 0.7), QPointF(x, y + s * 1.05))
            pt.drawLine(QPointF(x - s * 0.45, y + s * 1.05), QPointF(x + s * 0.45, y + s * 1.05))
        elif kind == "mute":
            pt.drawRoundedRect(QRectF(x - s * 0.38, y - s * 0.95, s * 0.76, s * 1.15), s * 0.36, s * 0.36)
            pt.drawArc(QRectF(x - s * 0.72, y - s * 0.4, s * 1.44, s * 1.1), 180 * 16, 180 * 16)
            pt.drawLine(QPointF(x - s * 0.9, y - s * 0.9), QPointF(x + s * 0.9, y + s * 0.9))
        elif kind == "stop":
            pt.setBrush(QColor(color.red(), color.green(), color.blue(), 110))
            pt.drawRoundedRect(QRectF(x - s * 0.62, y - s * 0.62, s * 1.24, s * 1.24), 2.0, 2.0)
        elif kind == "face":
            pt.drawEllipse(QPointF(x, y - s * 0.12), s * 0.68, s * 0.85)
            pt.setBrush(color)
            pt.drawEllipse(QPointF(x - s * 0.25, y - s * 0.28), 1.3, 1.3)
            pt.drawEllipse(QPointF(x + s * 0.25, y - s * 0.28), 1.3, 1.3)
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.drawArc(QRectF(x - s * 0.28, y + s * 0.05, s * 0.56, s * 0.35), 200 * 16, 140 * 16)
        elif kind == "core":
            pt.drawEllipse(c, s * 0.92, s * 0.92)
            pt.drawEllipse(c, s * 0.46, s * 0.46)
            pt.setBrush(color)
            pt.drawEllipse(c, s * 0.16, s * 0.16)
        elif kind == "hud":
            pt.drawEllipse(c, s * 0.88, s * 0.88)
            pt.drawLine(QPointF(x - s * 1.05, y), QPointF(x + s * 1.05, y))
            pt.drawLine(QPointF(x, y - s * 1.05), QPointF(x, y + s * 1.05))
        elif kind == "close":
            pt.drawLine(QPointF(x - s * 0.58, y - s * 0.58), QPointF(x + s * 0.58, y + s * 0.58))
            pt.drawLine(QPointF(x + s * 0.58, y - s * 0.58), QPointF(x - s * 0.58, y + s * 0.58))
        pt.restore()

    def _get_node_sprite(self, r: float, hex_col: str, hovered: bool, a_step: int) -> QPixmap:
        key = (round(r, 1), hex_col, hovered, a_step)
        pm = self._node_cache.get(key)
        if pm is not None:
            return pm
        if len(self._node_cache) > 24:
            self._node_cache.clear()
        half = int(math.ceil(r * 1.55)) + 2
        sz = half * 2
        pm = QPixmap(sz, sz)
        pm.fill(Qt.GlobalColor.transparent)
        bp = QPainter(pm)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = QPointF(half, half)
        a_sc = max(0.0, min(1.0, a_step / 10.0))

        glow_a = int((128 if hovered else 64) * a_sc)
        halo = QRadialGradient(c, r * 1.5)
        halo.setColorAt(0.55, _rgba(hex_col, glow_a))
        halo.setColorAt(1.0, _rgba(hex_col, 0))
        bp.setBrush(halo)
        bp.setPen(Qt.PenStyle.NoPen)
        bp.drawEllipse(c, r * 1.5, r * 1.5)

        bg = QRadialGradient(c, r)
        bg.setColorAt(0.0, _rgba(hex_col, int(58 * a_sc)))
        bg.setColorAt(0.75, _rgba("#010912", int(222 * a_sc)))
        bg.setColorAt(1.0, _rgba(hex_col, int(92 * a_sc)))
        bp.setBrush(bg)
        bp.setPen(QPen(_rgba(hex_col, int((255 if hovered else 210) * a_sc)), 1.6))
        bp.drawEllipse(c, r, r)
        bp.end()
        self._node_cache[key] = pm
        return pm

    def _draw_reactor_node(
        self, pt: QPainter, c: QPointF, r: float, hex_col: str,
        icon: str, hovered: bool, alpha_scale: float = 1.0,
        caption: str = "", spin_dir: float = 1.0,
    ) -> None:
        a_step = max(0, min(10, int(round(alpha_scale * 10))))
        if a_step <= 0:
            return
        sprite = self._get_node_sprite(r, hex_col, hovered, a_step)
        pt.drawPixmap(QPointF(c.x() - sprite.width() * 0.5, c.y() - sprite.height() * 0.5), sprite)

        # Counter-rotating segmented Stark arc ring
        seg_rect = QRectF(c.x() - (r + 3.5), c.y() - (r + 3.5), (r + 3.5) * 2, (r + 3.5) * 2)
        base_deg = (self._spin * spin_dir) % 360.0
        pt.setBrush(Qt.BrushStyle.NoBrush)
        pt.setPen(QPen(_rgba(hex_col, int(195 * alpha_scale)), 1.8))
        for k in range(3):
            pt.drawArc(seg_rect, int((base_deg + k * 120.0) * 16), int(72 * 16))

        # 12 precision radial tick marks (batched QLineF drawLines)
        a_base = math.radians(-base_deg * 0.4)
        step = math.pi / 6.0
        r_in, r_out = r - 5.2, r - 2.6
        ticks = [
            QLineF(c.x() + math.cos(a_base + t * step) * r_in, c.y() + math.sin(a_base + t * step) * r_in,
                 c.x() + math.cos(a_base + t * step) * r_out, c.y() + math.sin(a_base + t * step) * r_out)
            for t in range(12)
        ]
        pt.setPen(QPen(_rgba("#ffffff", int(120 * alpha_scale)), 0.8))
        pt.drawLines(ticks)

        self._draw_vector_icon(pt, c, r, icon, _rgba("#f0fbff", int(248 * alpha_scale)))

        if caption:
            pill_r = QRectF(c.x() - 36, c.y() + r + 7, 72, 14)
            pt.setBrush(_rgba("#020a14", int(215 * alpha_scale)))
            pt.setPen(QPen(_rgba(hex_col, int(190 * alpha_scale)), 0.9))
            pt.drawPath(_chamfer_path(pill_r, 3.0, 3.0, 3.0, 3.0))
            pt.setFont(QFont(_FONT_UI, 6, QFont.Weight.Bold))
            pt.setPen(_rgba(hex_col, int(245 * alpha_scale)))
            pt.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, caption[:14].upper())


# ── Floating Holographic Video Widget ────────────────────────────────────────

class HoloVideoWidget(HoloFloatWidget):
    """Resizable floating Stark holographic video player widget."""

    closed = pyqtSignal()

    def __init__(self, palette_fn=None, parent=None, on_mute_changed=None):
        super().__init__("VISUAL FEED", palette_fn=palette_fn, parent=parent,
                         resizable=True, code_tag="VID.05")
        self._min_resize = QSize(300, 210)
        self._on_mute_changed = on_mute_changed
        self._split = False
        self._playing = False
        self._muted = True
        self.resize(450, 296)
        self._close_btn.clicked.connect(self.stop)

        bl = self.body_layout()
        if _HAVE_MEDIA:
            self._scene = QGraphicsScene(self)
            self._item = QGraphicsVideoItem()
            self._scene.addItem(self._item)
            self._view = QGraphicsView(self._scene, self)
            self._view.setStyleSheet("background: #00040a; border: 1px solid #0a3f56;")
            self._view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._view.setFrameShape(QFrame.Shape.NoFrame)
            bl.addWidget(self._view, 1)

            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._player.setAudioOutput(self._audio)
            self._player.setVideoOutput(self._item)

            self._sound = QMediaPlayer(self)
            self._sound_out = QAudioOutput(self)
            self._sound.setAudioOutput(self._sound_out)

            self._item.nativeSizeChanged.connect(self._fit)
            self._sync_tmr = QTimer(self)
            self._sync_tmr.setInterval(700)
            self._sync_tmr.timeout.connect(self._sync_audio)
        else:
            self._scene = self._item = self._view = None
            self._player = self._audio = self._sound = self._sound_out = self._sync_tmr = None
            bl.addWidget(QLabel("QtMultimedia unavailable."))

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._play_btn = QPushButton("PAUSE")
        self._mute_btn = QPushButton("AUDIO OFF")
        for b in (self._play_btn, self._mute_btn):
            b.setFixedHeight(22)
            b.setFont(QFont(_FONT_UI, 7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(0, 30, 44, 150); color: #d4f2ff; "
                "border: 1px solid #009dc8; padding: 0 10px; }"
                "QPushButton:hover { border-color: #ffb347; color: #ffb347; }"
            )
        self._play_btn.clicked.connect(self._toggle_pause)
        self._mute_btn.clicked.connect(lambda: self.set_muted(not self._muted))
        bar.addWidget(self._play_btn)
        bar.addWidget(self._mute_btn)
        bar.addStretch()
        bl.addLayout(bar)
        self.hide()

    def is_playing(self) -> bool:
        return self._playing

    def open_video(self, source: str, title: str = "", muted: bool = True, audio_source: str = "") -> None:
        if not _HAVE_MEDIA or self._player is None:
            return
        self._title_lbl.setText(f"// {(title or 'VISUAL FEED')[:32].upper()}")
        self._split = bool(audio_source)
        self._muted = bool(muted)
        self._apply_mute()
        url = QUrl.fromLocalFile(source) if Path(source).exists() else QUrl(source)
        self._player.setSource(url)
        if self._split:
            self._sound.setSource(QUrl(audio_source))
        self._playing = True
        self.show()
        self.raise_()
        self._player.play()
        if self._split:
            self._sound.play()
            self._sync_tmr.start()
        self._play_btn.setText("PAUSE")
        QTimer.singleShot(150, self._fit)

    def stop(self) -> None:
        if self._sync_tmr:
            self._sync_tmr.stop()
        for pl in (self._player, self._sound):
            if pl:
                pl.stop()
                pl.setSource(QUrl())
        self._split = False
        self._playing = False
        self.hide()
        self.closed.emit()

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self._apply_mute()
        if self._on_mute_changed:
            self._on_mute_changed(self._playing and not self._muted)

    def _apply_mute(self) -> None:
        if self._audio:
            self._audio.setMuted(self._muted)
        if self._sound_out:
            self._sound_out.setMuted(self._muted)
        self._mute_btn.setText("AUDIO OFF" if self._muted else "AUDIO ON")

    def _toggle_pause(self) -> None:
        if not self._player:
            return
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
            if self._split:
                self._sound.pause()
            self._play_btn.setText("PLAY")
        else:
            self._player.play()
            if self._split:
                self._sound.play()
            self._play_btn.setText("PAUSE")

    def _sync_audio(self) -> None:
        if not (self._split and self._player and self._sound):
            return
        if abs(self._player.position() - self._sound.position()) > 280:
            self._sound.setPosition(self._player.position())

    def _fit(self, *_a) -> None:
        if not (self._item and self._view):
            return
        try:
            native = self._item.nativeSize()
            if native.isEmpty():
                return
            view = self._view.viewport().size()
            scale = min(view.width() / native.width(), view.height() / native.height())
            w, h = native.width() * scale, native.height() * scale
            self._item.setSize(QSizeF(w, h))
            self._scene.setSceneRect(0, 0, w, h)
            self._view.centerOn(self._item)
        except Exception:
            pass

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()


# ── Stark Biometric Clearance Dossier Card ───────────────────────────────────

class HoloIdentityCard(QWidget):
    """Animated Stark Industries biometric clearance card shown after verification."""

    def __init__(self, palette_fn=None, parent=None):
        super().__init__(parent)
        self._pal_fn = lambda fn=palette_fn: _full_pal(fn)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(440, 212)
        self._scan_y = 0.0

        self._opacity = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade.setDuration(360)
        self._fade.finished.connect(self._after_fade)
        self._hiding = False

        self._dismiss_tmr = QTimer(self)
        self._dismiss_tmr.setSingleShot(True)
        self._dismiss_tmr.setInterval(7500)
        self._dismiss_tmr.timeout.connect(self.dismiss)

        self._scan_tmr = QTimer(self)
        self._scan_tmr.setInterval(35)
        self._scan_tmr.timeout.connect(self._tick_scan)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 16, 16, 16)
        lay.setSpacing(16)

        self._photo_lbl = QLabel(self)
        self._photo_lbl.setFixedSize(112, 138)
        self._photo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._photo_lbl.setFont(QFont(_FONT_UI, 24, QFont.Weight.Bold))
        lay.addWidget(self._photo_lbl)

        col = QVBoxLayout()
        col.setSpacing(3)
        hdr = QHBoxLayout()
        self._role_lbl = QLabel("CLEARANCE // CREATOR")
        self._role_lbl.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        hdr.addWidget(self._role_lbl, 1)
        x_btn = QPushButton("×")
        x_btn.setFixedSize(20, 20)
        x_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        x_btn.setStyleSheet("QPushButton { background: transparent; color: #8adfff; border: none; font-size: 13px; }")
        x_btn.clicked.connect(self.dismiss)
        hdr.addWidget(x_btn)
        col.addLayout(hdr)

        self._name_lbl = QLabel("USER")
        self._name_lbl.setFont(QFont(_FONT_UI, 16, QFont.Weight.Bold))
        col.addWidget(self._name_lbl)

        self._meta_lbl = QLabel("")
        self._meta_lbl.setFont(QFont(_FONT_MONO, 8))
        self._meta_lbl.setWordWrap(True)
        col.addWidget(self._meta_lbl, 1)

        self._score_lbl = QLabel("")
        self._score_lbl.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        col.addWidget(self._score_lbl)
        lay.addLayout(col, 1)
        self.hide()

    def _tick_scan(self) -> None:
        if self.isVisible():
            self._scan_y = (self._scan_y + 0.03) % 1.0
            self.update()

    def show_profile(self, card: dict) -> None:
        p = self._pal_fn()
        role = str(card.get("role") or "normal").upper()
        accent = p["GREEN"] if role == "CREATOR" else p["PRI"]
        self._role_lbl.setText(f"CLEARANCE LEVEL 01  //  {role}")
        self._role_lbl.setStyleSheet(f"color: {_STARK_GOLD if role == 'CREATOR' else accent}; background: transparent;")
        self._name_lbl.setText(str(card.get("name") or "User").upper()[:24])
        self._name_lbl.setStyleSheet(f"color: {p['WHITE']}; background: transparent; letter-spacing: 1px;")

        meta_lines = []
        for label, key in (("SEX", "sex"), ("WEIGHT", "weight"), ("HEIGHT", "height")):
            val = str(card.get(key) or "").strip()
            meta_lines.append(f"{label:<6}  {val if val else '—'}")
        self._meta_lbl.setText("\n".join(meta_lines))
        self._meta_lbl.setStyleSheet(f"color: {p['TEXT']}; background: transparent; line-height: 1.5;")

        f_sc = float(card.get("face_score") or 0.0)
        v_sc = float(card.get("voice_score") or 0.0)
        s_txt = f"3D FACE {f_sc:.0%}"
        if role == "CREATOR" and v_sc > 0:
            s_txt += f"   //   VOICE {v_sc:.0%}"
        self._score_lbl.setText(s_txt)
        self._score_lbl.setStyleSheet(f"color: {accent}; background: transparent;")

        photo_bytes = card.get("photo_bytes")
        self._photo_lbl.setStyleSheet(
            f"background: rgba(2, 16, 28, 195); border: 1px solid {accent}; color: {accent};"
        )
        if photo_bytes:
            px = QPixmap()
            px.loadFromData(photo_bytes)
            if not px.isNull():
                self._photo_lbl.setPixmap(
                    px.scaled(108, 134, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                              Qt.TransformationMode.SmoothTransformation)
                )
            else:
                self._photo_lbl.setText(self._initials(card.get("name", "ID")))
        else:
            self._photo_lbl.clear()
            self._photo_lbl.setText(self._initials(card.get("name", "ID")))

        par = self.parentWidget()
        if par is not None:
            self.move((par.width() - self.width()) // 2, 74)
        self._hiding = False
        self.show()
        self.raise_()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._scan_tmr.start()
        self._dismiss_tmr.start()

    @staticmethod
    def _initials(name: str) -> str:
        parts = [w[0].upper() for w in str(name or "ID").split() if w]
        return "".join(parts[:2]) or "ID"

    def dismiss(self) -> None:
        self._dismiss_tmr.stop()
        self._hiding = True
        self._fade.stop()
        self._fade.setStartValue(self._opacity.opacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _after_fade(self) -> None:
        if self._hiding:
            self._scan_tmr.stop()
            self.hide()

    def enterEvent(self, e) -> None:
        self._dismiss_tmr.stop()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        if self.isVisible() and not self._hiding:
            self._dismiss_tmr.start(3500)
        super().leaveEvent(e)

    def paintEvent(self, _e) -> None:
        p = self._pal_fn()
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        outer = _chamfer_path(r, 18.0, 18.0, 5.0, 5.0)
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0.0, _rgba(p["PANEL2"], 236))
        grad.setColorAt(1.0, _rgba(p["DARK"], 224))
        pt.fillPath(outer, grad)
        pt.setPen(QPen(_rgba(p["PRI"], 70), 4.0))
        pt.drawPath(outer)
        pt.setPen(QPen(_rgba(p["PRI"], 230), 1.2))
        pt.drawPath(outer)

        # Gold top security stripe + vertical micro-barcode on right edge
        pt.setPen(QPen(_rgba(_STARK_GOLD, 225), 2.2))
        pt.drawLine(QPointF(r.left() + 20, r.top()), QPointF(r.left() + 110, r.top()))
        bx = r.right() - 10
        for i in range(18):
            w = 3 if i % 3 == 0 else 1.5
            pt.setPen(QPen(_rgba(p["PRI"], 115), w))
            pt.drawLine(QPointF(bx - 3, r.top() + 34 + i * 7.5), QPointF(bx + 2, r.top() + 34 + i * 7.5))

        # Subtle laser scan line across photo box
        sy = 16.0 + self._scan_y * 138.0
        pt.setPen(QPen(_rgba(p["GREEN"], 130), 1.5))
        pt.drawLine(QPointF(18.0, sy), QPointF(130.0, sy))
