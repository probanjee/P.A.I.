"""Stark-grade Holographic Live Intelligence & News Dashboard Widget for PAI.

Replaces plain terminal link dumps with a multi-widget floating holographic
dashboard featuring:
  • Zero visible raw URLs (links are stripped from headlines, snippets, & speech)
  • Real-Time Weather & Multi-Day Forecast micro-widget
  • Live Disaster Alert monitor micro-widget (USGS + GDACS + news)
  • 6 Category tabs: ALL, GENERAL, TECH, POLITICS, WEATHER, DISASTERS
  • 3 View formats: HEADLINES (fast scan), NEWSPAPER (editorial cards), VIDEO CLIPS
  • One-by-one PAI voice briefing controls (click any story or use Next / Prev / Auto)
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import intel_feed as _feed
from core.holo_widgets import HoloFloatWidget, _FONT_MONO, _FONT_UI, _STARK_GOLD, _full_pal


_SEV_COLORS = {
    "critical": "#ff3355",
    "warning": "#ff9e2c",
    "advisory": "#ffd166",
    "normal": "#00d4ff",
}

_CAT_BADGES = {
    "general": ("GENERAL", "#00d4ff"),
    "technology": ("TECH", "#38f5b8"),
    "politics": ("POLITICS", "#ffb347"),
    "weather": ("WEATHER", "#6cd4ff"),
    "disaster": ("DISASTER", "#ff4b66"),
}


class HoloIntelDashboardWidget(HoloFloatWidget):
    """Comprehensive floating holographic news, weather, & alert dashboard."""

    play_item_requested = pyqtSignal(dict)
    play_clip_requested = pyqtSignal(dict)
    stop_playback_requested = pyqtSignal()
    refresh_requested = pyqtSignal()

    def __init__(self, palette_fn: Callable[[], dict[str, str]] | None = None, parent: QWidget | None = None):
        super().__init__(
            title="LIVE INTEL DASHBOARD",
            palette_fn=palette_fn,
            parent=parent,
            closable=True,
            resizable=True,
            code_tag="INT.05",
        )
        self._min_resize.setWidth(560)
        self._min_resize.setHeight(390)
        self.resize(830, 520)

        self._items: list[dict[str, Any]] = []
        self._clips: list[dict[str, Any]] = []
        self._weather: dict[str, Any] = {}
        self._alerts: list[dict[str, Any]] = []
        self._active_category: str = "all"
        self._view_format: str = "newspaper"
        self._selected_index: int = 1
        self._playing_index: int = 0
        self._is_playing: bool = False
        self._auto_advance: bool = False
        self._topic_label: str = "WORLD & LIVE TELEMETRY"
        self._updated_at: str = "--:--:--"

        self._cat_buttons: dict[str, QPushButton] = {}
        self._fmt_buttons: dict[str, QPushButton] = {}
        self._forecast_pills: list[tuple[QLabel, QLabel]] = []

        self._build_ui()
        self.refresh_theme()
        self.hide()

    # ── UI Construction ────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        lay = self.body_layout()
        lay.setSpacing(7)

        # ── 1. Multi-Widget Top Telemetry Strip (Weather + Disaster Alerts) ──
        top_strip = QHBoxLayout()
        top_strip.setSpacing(8)

        # Left Sub-Widget: Real-Time Weather & Multi-Day Forecast
        self._wx_box = QFrame()
        self._wx_box.setObjectName("IntelWxBox")
        wx_lay = QVBoxLayout(self._wx_box)
        wx_lay.setContentsMargins(10, 7, 10, 7)
        wx_lay.setSpacing(4)

        wx_hdr = QHBoxLayout()
        wx_hdr.setSpacing(6)
        self._wx_tag = QLabel("WX // REAL-TIME & FORECAST")
        self._wx_tag.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        wx_hdr.addWidget(self._wx_tag, 1)
        self._wx_play_btn = QPushButton("▶ BRIEF WX")
        self._wx_play_btn.setFixedHeight(20)
        self._wx_play_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        self._wx_play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._wx_play_btn.clicked.connect(self._on_play_weather)
        wx_hdr.addWidget(self._wx_play_btn)
        wx_lay.addLayout(wx_hdr)

        wx_mid = QHBoxLayout()
        wx_mid.setSpacing(10)
        self._wx_temp_lbl = QLabel("--°C")
        self._wx_temp_lbl.setFont(QFont(_FONT_UI, 17, QFont.Weight.Bold))
        wx_mid.addWidget(self._wx_temp_lbl)

        wx_col = QVBoxLayout()
        wx_col.setSpacing(1)
        self._wx_place_lbl = QLabel("Locating telemetry…")
        self._wx_place_lbl.setFont(QFont(_FONT_UI, 9, QFont.Weight.Bold))
        self._wx_meta_lbl = QLabel("Feels --°  ·  Humidity --%  ·  Wind -- km/h")
        self._wx_meta_lbl.setFont(QFont(_FONT_MONO, 7))
        wx_col.addWidget(self._wx_place_lbl)
        wx_col.addWidget(self._wx_meta_lbl)
        wx_mid.addLayout(wx_col, 1)

        fc_row = QHBoxLayout()
        fc_row.setSpacing(4)
        for _ in range(3):
            pill = QFrame()
            pl = QVBoxLayout(pill)
            pl.setContentsMargins(6, 3, 6, 3)
            pl.setSpacing(0)
            d_lbl = QLabel("--")
            d_lbl.setFont(QFont(_FONT_MONO, 6, QFont.Weight.Bold))
            d_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v_lbl = QLabel("--/--°")
            v_lbl.setFont(QFont(_FONT_MONO, 7))
            v_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pl.addWidget(d_lbl)
            pl.addWidget(v_lbl)
            fc_row.addWidget(pill)
            self._forecast_pills.append((d_lbl, v_lbl))
        wx_mid.addLayout(fc_row)
        wx_lay.addLayout(wx_mid)
        top_strip.addWidget(self._wx_box, 3)

        # Right Sub-Widget: Live Disaster Alert Monitor
        self._alert_box = QFrame()
        self._alert_box.setObjectName("IntelAlertBox")
        al_lay = QVBoxLayout(self._alert_box)
        al_lay.setContentsMargins(10, 7, 10, 7)
        al_lay.setSpacing(4)

        al_hdr = QHBoxLayout()
        self._al_tag = QLabel("ALERT // DISASTER MONITOR")
        self._al_tag.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        al_hdr.addWidget(self._al_tag, 1)
        self._al_badge = QLabel("SCANNING")
        self._al_badge.setFont(QFont(_FONT_MONO, 6, QFont.Weight.Bold))
        al_hdr.addWidget(self._al_badge)
        al_lay.addLayout(al_hdr)

        self._al_title_lbl = QLabel("Monitoring global seismic & weather hazards")
        self._al_title_lbl.setFont(QFont(_FONT_UI, 9, QFont.Weight.Bold))
        self._al_title_lbl.setWordWrap(True)
        al_lay.addWidget(self._al_title_lbl, 1)

        al_bot = QHBoxLayout()
        self._al_src_lbl = QLabel("USGS · GDACS")
        self._al_src_lbl.setFont(QFont(_FONT_MONO, 7))
        al_bot.addWidget(self._al_src_lbl, 1)
        self._al_play_btn = QPushButton("▶ BRIEF ALERT")
        self._al_play_btn.setFixedHeight(20)
        self._al_play_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        self._al_play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._al_play_btn.clicked.connect(self._on_play_top_alert)
        al_bot.addWidget(self._al_play_btn)
        al_lay.addLayout(al_bot)
        top_strip.addWidget(self._alert_box, 2)

        lay.addLayout(top_strip)

        # ── 2. Category Tabs + Format Switcher Bar ──────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(5)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(4)
        short_labels = {
            "all": "ALL",
            "general": "GENERAL",
            "technology": "TECH",
            "politics": "POLITICS",
            "weather": "WEATHER",
            "disaster": "DISASTERS",
        }
        for key, _ in _feed.INTEL_CATEGORIES:
            btn = QPushButton(short_labels.get(key, key.upper()))
            btn.setFixedHeight(24)
            btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self.set_category(k))
            cat_row.addWidget(btn)
            self._cat_buttons[key] = btn
        bar.addLayout(cat_row, 1)

        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(3)
        fmt_glyphs = {
            "headlines": "≡ HEADLINES",
            "newspaper": "▤ NEWSPAPER",
            "clips": "▶ CLIPS",
        }
        for key, _ in _feed.VIEW_FORMATS:
            btn = QPushButton(fmt_glyphs[key])
            btn.setFixedHeight(24)
            btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self.set_view_format(k))
            fmt_row.addWidget(btn)
            self._fmt_buttons[key] = btn
        bar.addLayout(fmt_row)

        self._refresh_btn = QPushButton("↻")
        self._refresh_btn.setFixedSize(26, 24)
        self._refresh_btn.setFont(QFont(_FONT_MONO, 9, QFont.Weight.Bold))
        self._refresh_btn.setToolTip("Refresh live feeds")
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        bar.addWidget(self._refresh_btn)

        lay.addLayout(bar)

        # ── 3. Scrollable Feed Body (Zero terminal text, Zero raw links) ────
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().setAutoFillBackground(False)
        self._cards_host = QWidget()
        self._cards_host.setObjectName("IntelCardsHost")
        self._cards_lay = QVBoxLayout(self._cards_host)
        self._cards_lay.setContentsMargins(6, 6, 8, 6)
        self._cards_lay.setSpacing(8)
        self._scroll.setWidget(self._cards_host)
        lay.addWidget(self._scroll, 1)

        # ── 4. Interactive One-by-One P.A.I. Audio Briefing Controller Bar ──
        deck = QFrame()
        deck.setObjectName("IntelPlaybackDeck")
        self._deck_frame = deck
        dl = QHBoxLayout(deck)
        dl.setContentsMargins(10, 6, 10, 6)
        dl.setSpacing(8)

        self._prev_btn = QPushButton("◀ PREV")
        self._prev_btn.setFixedHeight(25)
        self._prev_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        self._prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._prev_btn.clicked.connect(self.play_previous)
        dl.addWidget(self._prev_btn)

        self._play_toggle_btn = QPushButton("▶ PLAY SELECTED")
        self._play_toggle_btn.setFixedHeight(25)
        self._play_toggle_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        self._play_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._play_toggle_btn.clicked.connect(self._on_main_play_toggle)
        dl.addWidget(self._play_toggle_btn)

        self._next_btn = QPushButton("NEXT ▶")
        self._next_btn.setFixedHeight(25)
        self._next_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        self._next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next_btn.clicked.connect(self.play_next)
        dl.addWidget(self._next_btn)

        self._auto_btn = QPushButton("1-BY-1 AUTO: OFF")
        self._auto_btn.setFixedHeight(25)
        self._auto_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        self._auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auto_btn.clicked.connect(self.toggle_auto_advance)
        dl.addWidget(self._auto_btn)

        self._now_lbl = QLabel("CLICK ANY STORY TO PLAY BY PAI")
        self._now_lbl.setFont(QFont(_FONT_MONO, 7))
        dl.addWidget(self._now_lbl, 1)

        self._ts_lbl = QLabel("LIVE")
        self._ts_lbl.setFont(QFont(_FONT_MONO, 7))
        dl.addWidget(self._ts_lbl)

        lay.addWidget(deck)

    # ── Data Ingestion & Public Control ────────────────────────────────────

    def set_bundle(self, bundle: dict[str, Any], topic: str = "") -> None:
        if not isinstance(bundle, dict):
            return
        if "items" in bundle and isinstance(bundle["items"], list):
            self._items = [dict(it) for it in bundle["items"]]
        if "clips" in bundle and isinstance(bundle["clips"], list):
            self._clips = [dict(it) for it in bundle["clips"]]
        if "weather" in bundle and isinstance(bundle["weather"], dict) and bundle["weather"]:
            self._weather = dict(bundle["weather"])
        if "alerts" in bundle and isinstance(bundle["alerts"], list):
            self._alerts = [dict(it) for it in bundle["alerts"]]
        if topic:
            self._topic_label = _feed.clean_inline_text(topic, max_len=48).upper()
        self._updated_at = str(bundle.get("updated_at") or datetime.now().strftime("%H:%M:%S"))

        if self._items and self._selected_index > len(self._items):
            self._selected_index = 1
        self._sync_telemetry_headers()
        self._sync_filter_styles()
        self._rebuild_cards()
        self._sync_playback_bar()

    def set_weather(self, weather: dict[str, Any]) -> None:
        if not isinstance(weather, dict) or not weather:
            return
        self._weather = dict(weather)
        wx_items = [
            it.to_dict() if hasattr(it, "to_dict") else dict(it)
            for it in (weather.get("items") or [])
        ]
        if wx_items:
            non_wx = [it for it in self._items if it.get("category") != "weather"]
            self._items = non_wx + wx_items
            for idx, it in enumerate(self._items, 1):
                it["index"] = idx
        self._sync_telemetry_headers()
        self._sync_filter_styles()
        self._rebuild_cards()

    def set_category(self, category: str) -> None:
        cat = (category or "all").strip().lower()
        aliases = {"tech": "technology", "disasters": "disaster", "alerts": "disaster", "news": "general"}
        cat = aliases.get(cat, cat)
        valid = {k for k, _ in _feed.INTEL_CATEGORIES}
        if cat not in valid:
            cat = "all"
        self._active_category = cat
        self._sync_filter_styles()
        self._rebuild_cards()

    def set_view_format(self, fmt: str) -> None:
        f = (fmt or "newspaper").strip().lower()
        aliases = {"video": "clips", "video clips": "clips", "clip": "clips", "list": "headlines", "cards": "newspaper"}
        f = aliases.get(f, f)
        valid = {k for k, _ in _feed.VIEW_FORMATS}
        if f not in valid:
            f = "newspaper"
        self._view_format = f
        self._sync_filter_styles()
        self._rebuild_cards()

    def set_playing_state(self, index: int, is_playing: bool) -> None:
        self._playing_index = max(0, int(index))
        if index > 0:
            self._selected_index = int(index)
        self._is_playing = bool(is_playing)
        self._rebuild_cards()
        self._sync_playback_bar()

    def toggle_auto_advance(self) -> None:
        self._auto_advance = not self._auto_advance
        self._sync_filter_styles()
        self._sync_playback_bar()

    def is_auto_advance(self) -> bool:
        return bool(self._auto_advance)

    def visible_items(self) -> list[dict[str, Any]]:
        src = self._clips if self._view_format == "clips" else self._items
        if self._active_category == "all":
            return list(src)
        return [it for it in src if str(it.get("category") or "").lower() == self._active_category]

    def find_item(self, index: int | None = None, query: str = "") -> dict[str, Any] | None:
        pool = self.visible_items() or self._items
        if index is not None and int(index) > 0:
            target_idx = int(index)
            for it in self._items + pool:
                if int(it.get("index") or 0) == target_idx:
                    return it
            if 1 <= target_idx <= len(pool):
                return pool[target_idx - 1]
        q = (query or "").strip().lower()
        if q:
            for it in pool + self._items:
                hay = f"{it.get('title', '')} {it.get('source', '')} {it.get('category', '')}".lower()
                if q in hay:
                    return it
        return pool[0] if pool else (self._items[0] if self._items else None)

    def play_by_index(self, index: int | None = None, query: str = "") -> dict[str, Any] | None:
        it = self.find_item(index=index, query=query)
        if it is None:
            return None
        self._selected_index = int(it.get("index") or 1)
        self.set_playing_state(self._selected_index, True)
        self.play_item_requested.emit(dict(it))
        return it

    def play_next(self) -> dict[str, Any] | None:
        pool = self.visible_items() or self._items
        if not pool:
            return None
        cur_pos = -1
        for i, it in enumerate(pool):
            if int(it.get("index") or 0) == self._selected_index:
                cur_pos = i
                break
        nxt = pool[(cur_pos + 1) % len(pool)]
        return self.play_by_index(index=int(nxt.get("index") or 1))

    def play_previous(self) -> dict[str, Any] | None:
        pool = self.visible_items() or self._items
        if not pool:
            return None
        cur_pos = 0
        for i, it in enumerate(pool):
            if int(it.get("index") or 0) == self._selected_index:
                cur_pos = i
                break
        prv = pool[(cur_pos - 1) % len(pool)]
        return self.play_by_index(index=int(prv.get("index") or 1))

    def state_snapshot(self) -> dict[str, Any]:
        return {
            "visible": not self.isHidden(),
            "category": self._active_category,
            "format": self._view_format,
            "count": len(self._items),
            "visible_count": len(self.visible_items()),
            "playing_index": self._playing_index,
            "is_playing": self._is_playing,
            "auto_advance": self._auto_advance,
            "updated_at": self._updated_at,
        }

    # ── Telemetry Header Synchronization ───────────────────────────────────

    def _sync_telemetry_headers(self) -> None:
        p = self._pal_fn()
        wx = self._weather or {}
        if wx.get("ok"):
            temp = wx.get("temp_c")
            self._wx_temp_lbl.setText(f"{temp}°C" if temp is not None else "--°C")
            self._wx_place_lbl.setText(f"{wx.get('place', 'Local')}  ·  {wx.get('condition', '')}")
            self._wx_meta_lbl.setText(
                f"Feels {wx.get('feels_like_c', '--')}°C  ·  "
                f"Hum {wx.get('humidity', '--')}%  ·  Wind {wx.get('wind_kmh', '--')} km/h"
            )
            fc = wx.get("forecast") or []
            for idx, (dlbl, vlbl) in enumerate(self._forecast_pills):
                if idx < len(fc):
                    fitem = fc[idx]
                    dlbl.setText(str(fitem.get("day_label") or "--"))
                    lo = fitem.get("min_c")
                    hi = fitem.get("max_c")
                    vlbl.setText(
                        f"{round(lo)}/{round(hi)}°" if (lo is not None and hi is not None) else "--"
                    )
                else:
                    dlbl.setText("--")
                    vlbl.setText("--")
        else:
            self._wx_temp_lbl.setText("LIVE")
            self._wx_place_lbl.setText("Real-Time Weather Telemetry")
            self._wx_meta_lbl.setText("Click BRIEF WX or ask PAI for local weather & forecast")

        alerts = self._alerts or [it for it in self._items if it.get("category") == "disaster"]
        if alerts:
            top = alerts[0]
            sev = str(top.get("severity") or "warning").lower()
            scol = _SEV_COLORS.get(sev, p["ACC"])
            self._al_badge.setText(f"{sev.upper()} ({len(alerts)})")
            self._al_badge.setStyleSheet(
                f"color: {scol}; background: rgba(40,8,14,180); border: 1px solid {scol}; "
                "border-radius: 3px; padding: 1px 6px;"
            )
            self._al_title_lbl.setText(str(top.get("title") or "Active hazard alert")[:95])
            self._al_src_lbl.setText(f"{top.get('source', 'ALERT WIRE')} · {top.get('published', 'LIVE')}")
        else:
            self._al_badge.setText("ALL CLEAR")
            self._al_badge.setStyleSheet(
                f"color: {p['GREEN']}; background: rgba(0,30,18,180); border: 1px solid {p['GREEN']}; "
                "border-radius: 3px; padding: 1px 6px;"
            )
            self._al_title_lbl.setText("No high-severity global disaster alerts in feed window.")
            self._al_src_lbl.setText("USGS SEISMIC · GDACS MONITOR")

    # ── Cards Rendering (Headlines / Newspaper / Short Video Clips) ────────

    def _clear_cards(self) -> None:
        while self._cards_lay.count():
            child = self._cards_lay.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _rebuild_cards(self) -> None:
        self._clear_cards()
        p = self._pal_fn()
        pool = self.visible_items()
        if not pool:
            empty = QLabel(
                "No updates currently loaded for this category.\n"
                "Click ↻ to refresh live feeds or ask PAI to check this category."
            )
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setFont(QFont(_FONT_UI, 10))
            empty.setStyleSheet(f"color: {p['TEXT_MED']}; padding: 36px; background: transparent;")
            self._cards_lay.addWidget(empty)
            self._cards_lay.addStretch(1)
            self._cards_host.update()
            return

        if self._view_format == "headlines":
            for it in pool:
                self._cards_lay.addWidget(self._make_headline_row(it, p))
        else:
            card_fn = self._make_clip_card if self._view_format == "clips" else self._make_newspaper_card
            grid_w = QWidget()
            grid_w.setStyleSheet("background: transparent;")
            grid = QGridLayout(grid_w)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(8)
            for idx, it in enumerate(pool):
                grid.addWidget(card_fn(it, p), idx // 2, idx % 2)
            self._cards_lay.addWidget(grid_w)

        self._cards_lay.addStretch(1)
        self._cards_host.update()
        self._scroll.viewport().update()

    def _card_accent(self, it: dict[str, Any], p: dict[str, str]) -> tuple[str, str]:
        cat = str(it.get("category") or "general").lower()
        label, col = _CAT_BADGES.get(cat, ("NEWS", p["PRI"]))
        if cat == "general":
            col = p["PRI"]
        return label, col

    def _make_headline_row(self, it: dict[str, Any], p: dict[str, str]) -> QFrame:
        idx = int(it.get("index") or 0)
        is_active = self._is_playing and (idx == self._playing_index)
        cat_lbl, cat_col = self._card_accent(it, p)

        card = QFrame()
        border = p["GREEN"] if is_active else p["BORDER"]
        bg = "rgba(0, 34, 48, 200)" if is_active else "rgba(4, 18, 30, 175)"
        card.setStyleSheet(
            f"QFrame {{ background: {bg}; border: 1px solid {border}; border-radius: 5px; }}"
        )
        hl = QHBoxLayout(card)
        hl.setContentsMargins(10, 7, 10, 7)
        hl.setSpacing(9)

        num = QLabel(f"#{idx}")
        num.setFixedWidth(26)
        num.setAlignment(Qt.AlignmentFlag.AlignCenter)
        num.setFont(QFont(_FONT_MONO, 8, QFont.Weight.Bold))
        num.setStyleSheet(
            f"color: {p['DARK']}; background: {p['GREEN'] if is_active else cat_col}; "
            "border-radius: 3px; padding: 2px 0;"
        )
        hl.addWidget(num)

        tag = QLabel(cat_lbl)
        tag.setFixedWidth(68)
        tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tag.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        tag.setStyleSheet(f"color: {cat_col}; background: transparent; border: none;")
        hl.addWidget(tag)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(1)
        title = QLabel(_feed.clean_inline_text(str(it.get("title") or ""), 135))
        title.setFont(QFont(_FONT_UI, 9, QFont.Weight.Bold))
        title.setWordWrap(True)
        title.setStyleSheet(f"color: {p['WHITE']}; background: transparent; border: none;")
        src = QLabel(f"{it.get('source', 'WIRE')}  ·  {it.get('published', 'LIVE')}")
        src.setFont(QFont(_FONT_MONO, 7))
        src.setStyleSheet(f"color: {p['TEXT_DIM']}; background: transparent; border: none;")
        txt_col.addWidget(title)
        txt_col.addWidget(src)
        hl.addLayout(txt_col, 1)

        btn = QPushButton("● ON AIR" if is_active else "▶ PLAY")
        btn.setFixedSize(74, 25)
        btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            f"QPushButton {{ background: {'rgba(0,48,26,220)' if is_active else 'rgba(0,42,64,190)'}; "
            f"color: {p['GREEN'] if is_active else p['PRI']}; "
            f"border: 1px solid {p['GREEN'] if is_active else p['BORDER_B']}; border-radius: 3px; }}"
        )
        btn.clicked.connect(lambda _, item=it: self._toggle_card_play(item))
        hl.addWidget(btn)
        return card

    def _make_newspaper_card(self, it: dict[str, Any], p: dict[str, str]) -> QFrame:
        idx = int(it.get("index") or 0)
        is_active = self._is_playing and (idx == self._playing_index)
        cat_lbl, cat_col = self._card_accent(it, p)

        card = QFrame()
        border = p["GREEN"] if is_active else p["BORDER"]
        bg = "rgba(0, 34, 48, 205)" if is_active else "rgba(4, 18, 30, 185)"
        card.setStyleSheet(
            f"QFrame {{ background: {bg}; border: 1px solid {border}; "
            f"border-top: 2px solid {p['GREEN'] if is_active else cat_col}; border-radius: 5px; }}"
        )
        vl = QVBoxLayout(card)
        vl.setContentsMargins(11, 9, 11, 9)
        vl.setSpacing(5)

        meta = QHBoxLayout()
        meta.setSpacing(6)
        b = QLabel(f"#{idx} · {cat_lbl}")
        b.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        b.setStyleSheet(f"color: {cat_col}; background: transparent; border: none;")
        meta.addWidget(b, 1)
        src = QLabel(f"{it.get('source', 'WIRE')} · {it.get('published', 'LIVE')}")
        src.setFont(QFont(_FONT_MONO, 7))
        src.setStyleSheet(f"color: {p['TEXT_DIM']}; background: transparent; border: none;")
        meta.addWidget(src)
        vl.addLayout(meta)

        title = QLabel(_feed.clean_inline_text(str(it.get("title") or ""), 135))
        title.setFont(QFont("Georgia", 10, QFont.Weight.Bold))
        title.setWordWrap(True)
        title.setStyleSheet(f"color: {p['WHITE']}; background: transparent; border: none;")
        vl.addWidget(title)

        lead = QLabel(_feed.clean_inline_text(str(it.get("snippet") or ""), 200))
        lead.setFont(QFont(_FONT_UI, 8))
        lead.setWordWrap(True)
        lead.setStyleSheet(f"color: {p['TEXT']}; background: transparent; border: none;")
        vl.addWidget(lead, 1)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        play_btn = QPushButton("● ON AIR (STOP)" if is_active else "▶ PLAY BRIEF BY PAI")
        play_btn.setFixedHeight(23)
        play_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        play_btn.setStyleSheet(
            f"QPushButton {{ background: {'rgba(0,48,26,220)' if is_active else 'rgba(0,36,56,195)'}; "
            f"color: {p['GREEN'] if is_active else p['PRI']}; "
            f"border: 1px solid {p['GREEN'] if is_active else p['BORDER_B']}; border-radius: 3px; padding: 0 9px; }}"
        )
        play_btn.clicked.connect(lambda _, item=it: self._toggle_card_play(item))
        foot.addWidget(play_btn)

        clip_btn = QPushButton("🎬 CLIP")
        clip_btn.setFixedHeight(23)
        clip_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        clip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clip_btn.setToolTip("Watch related short news clip inside HUD")
        clip_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(12,24,38,180); color: {_STARK_GOLD}; "
            f"border: 1px solid {_STARK_GOLD}; border-radius: 3px; padding: 0 8px; }}"
        )
        clip_btn.clicked.connect(lambda _, item=it: self.play_clip_requested.emit(dict(item)))
        foot.addWidget(clip_btn)
        foot.addStretch(1)
        vl.addLayout(foot)
        return card

    def _make_clip_card(self, it: dict[str, Any], p: dict[str, str]) -> QFrame:
        idx = int(it.get("index") or 0)
        is_active = self._is_playing and (idx == self._playing_index)
        cat_lbl, cat_col = self._card_accent(it, p)

        card = QFrame()
        border = p["GREEN"] if is_active else p["BORDER_B"]
        card.setStyleSheet(
            f"QFrame {{ background: rgba(4, 16, 28, 195); border: 1px solid {border}; border-radius: 6px; }}"
        )
        vl = QVBoxLayout(card)
        vl.setContentsMargins(10, 9, 10, 9)
        vl.setSpacing(6)

        # Broadcast Screen Preview Header (clean holographic reel banner)
        screen = QFrame()
        screen.setFixedHeight(58)
        screen.setStyleSheet(
            f"QFrame {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            f"stop:0 rgba(2,24,40,235), stop:1 rgba(10,42,64,210)); "
            f"border: 1px solid {cat_col}; border-radius: 4px; }}"
        )
        sl = QHBoxLayout(screen)
        sl.setContentsMargins(10, 6, 10, 6)
        sl.setSpacing(8)
        play_ico = QLabel("▶")
        play_ico.setFixedSize(32, 32)
        play_ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        play_ico.setFont(QFont(_FONT_UI, 12, QFont.Weight.Bold))
        play_ico.setStyleSheet(
            f"color: {p['DARK']}; background: {cat_col}; border-radius: 16px; border: none;"
        )
        sl.addWidget(play_ico)

        info = QVBoxLayout()
        info.setSpacing(1)
        b_lbl = QLabel(f"SHORT CLIP #{idx}  ·  {cat_lbl}")
        b_lbl.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        b_lbl.setStyleSheet(f"color: {cat_col}; background: transparent; border: none;")
        d_lbl = QLabel(f"{it.get('source', 'BROADCAST')}  ·  {it.get('duration') or 'BRIEF'}")
        d_lbl.setFont(QFont(_FONT_MONO, 7))
        d_lbl.setStyleSheet(f"color: {p['TEXT_MED']}; background: transparent; border: none;")
        info.addWidget(b_lbl)
        info.addWidget(d_lbl)
        sl.addLayout(info, 1)
        vl.addWidget(screen)

        title = QLabel(_feed.clean_inline_text(str(it.get("title") or ""), 130))
        title.setFont(QFont(_FONT_UI, 9, QFont.Weight.Bold))
        title.setWordWrap(True)
        title.setStyleSheet(f"color: {p['WHITE']}; background: transparent; border: none;")
        vl.addWidget(title)

        snip = QLabel(_feed.clean_inline_text(str(it.get("snippet") or ""), 150))
        snip.setFont(QFont(_FONT_UI, 8))
        snip.setWordWrap(True)
        snip.setStyleSheet(f"color: {p['TEXT_MED']}; background: transparent; border: none;")
        vl.addWidget(snip, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        w_btn = QPushButton("▶ WATCH CLIP")
        w_btn.setFixedHeight(23)
        w_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        w_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        w_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(25,20,4,200); color: {_STARK_GOLD}; "
            f"border: 1px solid {_STARK_GOLD}; border-radius: 3px; padding: 0 9px; }}"
        )
        w_btn.clicked.connect(lambda _, item=it: self.play_clip_requested.emit(dict(item)))
        row.addWidget(w_btn)

        n_btn = QPushButton("⏹ STOP" if is_active else "▶ PAI NARRATE")
        n_btn.setFixedHeight(23)
        n_btn.setFont(QFont(_FONT_MONO, 7, QFont.Weight.Bold))
        n_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        n_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(0,36,56,195); color: {p['GREEN'] if is_active else p['PRI']}; "
            f"border: 1px solid {p['GREEN'] if is_active else p['BORDER_B']}; border-radius: 3px; padding: 0 9px; }}"
        )
        n_btn.clicked.connect(lambda _, item=it: self._toggle_card_play(item))
        row.addWidget(n_btn)
        row.addStretch(1)
        vl.addLayout(row)
        return card

    # ── Playback Actions ───────────────────────────────────────────────────

    def _toggle_card_play(self, item: dict[str, Any]) -> None:
        idx = int(item.get("index") or 1)
        if self._is_playing and self._playing_index == idx:
            self.set_playing_state(0, False)
            self.stop_playback_requested.emit()
        else:
            self.play_by_index(index=idx)

    def _on_main_play_toggle(self) -> None:
        if self._is_playing:
            self.set_playing_state(0, False)
            self.stop_playback_requested.emit()
        else:
            self.play_by_index(index=self._selected_index or 1)

    def _on_play_weather(self) -> None:
        wx_items = [it for it in self._items if it.get("category") == "weather"]
        if wx_items:
            self.play_by_index(index=int(wx_items[0].get("index") or 1))
        else:
            summary = str(self._weather.get("summary") or "Fetching real-time weather and forecast now.")
            self.play_item_requested.emit({
                "index": 0,
                "category": "weather",
                "title": f"Weather & Forecast — {self._weather.get('place', 'Local Area')}",
                "snippet": f"{summary} {self._weather.get('forecast_summary', '')}".strip(),
                "source": "OPEN-METEO LIVE",
            })

    def _on_play_top_alert(self) -> None:
        alerts = self._alerts or [it for it in self._items if it.get("category") == "disaster"]
        if alerts:
            top = alerts[0]
            self.play_by_index(index=int(top.get("index") or 0), query=str(top.get("title") or ""))
        else:
            self.play_item_requested.emit({
                "index": 0,
                "category": "disaster",
                "title": "Disaster Alert Monitor Status",
                "snippet": "All clear — no critical global seismic or weather disaster alerts are currently flagged.",
                "source": "USGS & GDACS",
            })

    def _sync_playback_bar(self) -> None:
        p = self._pal_fn()
        if self._is_playing and self._playing_index > 0:
            cur = self.find_item(index=self._playing_index) or {}
            title = _feed.clean_inline_text(str(cur.get("title") or ""), 54)
            self._play_toggle_btn.setText("⏹ STOP")
            self._now_lbl.setText(f"● ON AIR #{self._playing_index}: {title}")
            self._now_lbl.setStyleSheet(f"color: {p['GREEN']}; background: transparent;")
        else:
            self._play_toggle_btn.setText(f"▶ PLAY #{self._selected_index or 1} BY PAI")
            self._now_lbl.setText("CLICK ANY STORY OR SAY 'PAI PLAY NUMBER 3'")
            self._now_lbl.setStyleSheet(f"color: {p['TEXT_MED']}; background: transparent;")
        self._ts_lbl.setText(f"SYNC {self._updated_at}")

    # ── Live Theme Styling ─────────────────────────────────────────────────

    def _sync_filter_styles(self) -> None:
        p = self._pal_fn()
        counts = {"all": len(self._items)}
        for k, _ in _feed.INTEL_CATEGORIES:
            if k != "all":
                counts[k] = sum(1 for it in self._items if it.get("category") == k)

        short_labels = {
            "all": "ALL",
            "general": "GENERAL",
            "technology": "TECH",
            "politics": "POLITICS",
            "weather": "WEATHER",
            "disaster": "DISASTERS",
        }
        for key, btn in self._cat_buttons.items():
            cnt = counts.get(key, 0)
            btn.setText(f"{short_labels[key]} ({cnt})" if cnt else short_labels[key])
            active = (key == self._active_category)
            btn.setStyleSheet(
                f"QPushButton {{ background: {p['PRI_GHO'] if active else 'rgba(4,16,28,170)'}; "
                f"color: {p['WHITE'] if active else p['TEXT_MED']}; "
                f"border: 1px solid {p['PRI'] if active else p['BORDER']}; border-radius: 3px; padding: 0 7px; }}"
            )

        for key, btn in self._fmt_buttons.items():
            active = (key == self._view_format)
            btn.setStyleSheet(
                f"QPushButton {{ background: {'rgba(32,24,4,195)' if active else 'rgba(4,16,28,170)'}; "
                f"color: {_STARK_GOLD if active else p['TEXT_MED']}; "
                f"border: 1px solid {_STARK_GOLD if active else p['BORDER']}; border-radius: 3px; padding: 0 7px; }}"
            )

        self._auto_btn.setText(f"1-BY-1 AUTO: {'ON' if self._auto_advance else 'OFF'}")
        self._auto_btn.setStyleSheet(
            f"QPushButton {{ background: {'rgba(0,38,22,190)' if self._auto_advance else 'rgba(4,16,28,175)'}; "
            f"color: {p['GREEN'] if self._auto_advance else p['TEXT_MED']}; "
            f"border: 1px solid {p['GREEN'] if self._auto_advance else p['BORDER']}; border-radius: 3px; padding: 0 8px; }}"
        )

    def refresh_theme(self) -> None:
        super().refresh_theme()
        if not hasattr(self, "_wx_box"):
            return
        p = self._pal_fn()
        box_qss = (
            f"QFrame {{ background: rgba(4, 16, 28, 185); border: 1px solid {p['BORDER']}; border-radius: 5px; }}"
        )
        self._wx_box.setStyleSheet(box_qss)
        self._alert_box.setStyleSheet(box_qss)
        self._deck_frame.setStyleSheet(box_qss)

        self._wx_tag.setStyleSheet(f"color: {p['PRI']}; background: transparent; border: none;")
        self._wx_temp_lbl.setStyleSheet(f"color: {p['WHITE']}; background: transparent; border: none;")
        self._wx_place_lbl.setStyleSheet(f"color: {p['TEXT']}; background: transparent; border: none;")
        self._wx_meta_lbl.setStyleSheet(f"color: {p['TEXT_DIM']}; background: transparent; border: none;")
        self._al_tag.setStyleSheet(f"color: {_STARK_GOLD}; background: transparent; border: none;")
        self._al_title_lbl.setStyleSheet(f"color: {p['WHITE']}; background: transparent; border: none;")
        self._al_src_lbl.setStyleSheet(f"color: {p['TEXT_DIM']}; background: transparent; border: none;")
        self._ts_lbl.setStyleSheet(f"color: {p['TEXT_DIM']}; background: transparent; border: none;")

        for dlbl, vlbl in self._forecast_pills:
            par = dlbl.parentWidget()
            if par:
                par.setStyleSheet(
                    f"QFrame {{ background: rgba(2,12,22,190); border: 1px solid {p['BORDER']}; border-radius: 3px; }}"
                )
            dlbl.setStyleSheet(f"color: {p['PRI']}; background: transparent; border: none;")
            vlbl.setStyleSheet(f"color: {p['WHITE']}; background: transparent; border: none;")

        mini_btn = (
            f"QPushButton {{ background: rgba(0,32,48,185); color: {p['PRI']}; "
            f"border: 1px solid {p['BORDER_B']}; border-radius: 3px; padding: 0 8px; }}"
            f"QPushButton:hover {{ color: {p['WHITE']}; border-color: {p['PRI']}; }}"
        )
        for btn in (self._wx_play_btn, self._al_play_btn, self._prev_btn, self._play_toggle_btn, self._next_btn, self._refresh_btn):
            btn.setStyleSheet(mini_btn)

        self._cards_host.setStyleSheet(
            "QWidget#IntelCardsHost { background: rgba(2, 11, 20, 225); }"
        )
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background: rgba(2, 11, 20, 225); border: 1px solid {p['BORDER']}; border-radius: 5px; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 6px; border: none; }}"
            f"QScrollBar::handle:vertical {{ background: {p['BORDER_B']}; border-radius: 3px; min-height: 20px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
        )
        self._sync_telemetry_headers()
        self._sync_filter_styles()
        self._rebuild_cards()
        self._sync_playback_bar()
