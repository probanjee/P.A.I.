"""Native PyQt6 Holographic Operations Deck (OPS.06) for v2.0 Capabilities.

100% pure Qt + custom QPainter holographic telemetry (zero HTML / localhost web views):
  1. CALLS     — Zero-cost Android ADB + Bluetooth HFP dialer & bilingual transcript
  2. MEMORY    — Durable Memory Consolidator inspector, search, pin/unpin & latency strip
  3. CONTROL   — Autonomous Desktop Observe->Plan->Act->Verify trace & live UIA inspect
  4. SOCIAL    — Multi-platform planner (IG/FB/LI/X/YT/Local), drafts, ER%/CTR% metrics
  5. SALES     — Revenue/funnel QPainter sparkline chart, CSV/Gmail sync & ML anomaly alerts
  6. AUTOPILOT — Room/Idle Presence monitor, unattended workflow queue & Creator approvals
"""
from __future__ import annotations

import math
import threading
from typing import Any, Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.holo_widgets import HoloFloatWidget, _full_pal

_OPS_TABS: tuple[tuple[str, str], ...] = (
    ("calls", "📞 CALLS"),
    ("memory", "🧠 MEMORY"),
    ("control", "🖥 CONTROL"),
    ("social", "📣 SOCIAL"),
    ("sales", "📈 SALES"),
    ("autopilot", "🤖 AUTOPILOT"),
)

_CREATOR_VISIBLE = frozenset({"creator", "creator_pending_voice", "unconfigured"})


class _SalesSparklineChart(QWidget):
    """Pure QPainter glowing bar + trend line chart for holographic Sales analytics."""

    def __init__(self, palette_fn: Callable[[], dict], parent=None):
        super().__init__(parent)
        self._pal_fn = palette_fn
        self._series: list[tuple[str, float]] = []
        self._anomalies: set[str] = set()
        self.setMinimumHeight(96)

    def set_series(self, series: list[tuple[str, float]], anomalies: list[dict] | None = None) -> None:
        self._series = list(series or [])[-14:]
        self._anomalies = {str(a.get("date") or "") for a in (anomalies or [])}
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = _full_pal(self._pal_fn)
        pri = QColor(pal.get("PRI", "#00d4ff"))
        acc = QColor(pal.get("ACC2", "#ff4da6"))
        txt = QColor(pal.get("TEXT", "#cceeff"))
        dim = QColor(pal.get("DIM", "#4b7b94"))

        w, h = float(self.width()), float(self.height())
        p.fillRect(self.rect(), QColor(6, 14, 24, 150))
        pen_grid = QPen(QColor(pri.red(), pri.green(), pri.blue(), 42), 1.0)
        p.setPen(pen_grid)
        for frac in (0.25, 0.5, 0.75):
            y = h * frac
            p.drawLine(8, int(y), int(w - 8), int(y))

        if not self._series:
            p.setPen(dim)
            p.setFont(QFont("Courier New", 8))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "NO SALES DATA IMPORTED — CLICK [CSV/GMAIL SYNC]")
            return

        vals = [max(0.0, float(v)) for _, v in self._series]
        mx = max(vals) if max(vals) > 0 else 1.0
        n = len(self._series)
        pad_x, pad_y = 14.0, 14.0
        usable_w = max(20.0, w - 2.0 * pad_x)
        usable_h = max(20.0, h - 2.0 * pad_y - 12.0)
        slot_w = usable_w / max(1, n)
        bar_w = max(4.0, min(18.0, slot_w * 0.55))

        line_path = QPainterPath()
        for i, (day, val) in enumerate(self._series):
            cx = pad_x + (i + 0.5) * slot_w
            bh = (max(0.0, val) / mx) * usable_h
            by = h - pad_y - bh
            is_anom = day in self._anomalies
            c = acc if is_anom else pri

            grad = QLinearGradient(cx, by, cx, h - pad_y)
            grad.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), 200))
            grad.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 40))
            p.fillRect(int(cx - bar_w / 2), int(by), int(bar_w), int(max(2.0, bh)), grad)

            if i == 0:
                line_path.moveTo(cx, by)
            else:
                line_path.lineTo(cx, by)

        p.setPen(QPen(QColor(txt.red(), txt.green(), txt.blue(), 190), 1.6))
        p.drawPath(line_path)


class HoloOpsWidget(HoloFloatWidget):
    """Unified Stark Holographic Deck for P.A.I. v2.0 Capabilities (OPS.06)."""

    _bg_done_sig = pyqtSignal(str, str)

    def __init__(self, palette_fn=None, parent=None, logger_cb: Callable[[str], None] | None = None):
        super().__init__(
            title="HOLO OPERATIONS DECK",
            code_tag="OPS.06",
            palette_fn=palette_fn,
            parent=parent,
        )
        self._logger = logger_cb or (lambda _m: None)
        self._sec = None
        self._tab_btns: dict[str, QPushButton] = {}
        self._tab_index: dict[str, int] = {}
        self.resize(560, 460)
        self.setMinimumSize(460, 380)

        self._bg_done_sig.connect(self._on_bg_done)
        self._build_ui()
        self.select_tab("calls")
        self.hide()

    def set_security_manager(self, security_manager) -> None:
        self._sec = security_manager
        if self.isVisible():
            self.refresh_active_tab()

    def _sec_mode(self) -> str:
        return str(getattr(self._sec, "mode", "creator") or "creator")

    def _is_creator_visible(self) -> bool:
        return self._sec_mode() in _CREATOR_VISIBLE

    def open_tab(self, tab: str = "calls") -> None:
        self.show()
        self.raise_()
        self.select_tab(tab)

    def select_tab(self, tab: str) -> None:
        key = (tab or "calls").strip().lower()
        idx = self._tab_index.get(key, 0)
        self._stack.setCurrentIndex(idx)
        self._sync_tab_styles(key)
        self.refresh_active_tab()

    def _btn_qss(self, active: bool = False, danger: bool = False) -> str:
        pal = _full_pal(self._pal_fn)
        pri = pal.get("PRI", "#00d4ff")
        txt = pal.get("TEXT", "#cceeff")
        bg = "rgba(0, 180, 230, 68)" if active else "rgba(8, 22, 38, 170)"
        bdr = pri if active else "rgba(0, 190, 235, 95)"
        if danger:
            bg = "rgba(180, 24, 52, 165)"
            bdr = "#ff4466"
            txt = "#ffffff"
        return (
            f"QPushButton {{ background: {bg}; color: {txt}; border: 1px solid {bdr}; "
            "border-radius: 3px; font-family: 'Courier New'; font-size: 9px; "
            "font-weight: bold; padding: 3px 6px; }"
            f"QPushButton:hover {{ background: rgba(0, 212, 255, 95); color: #ffffff; }}"
        )

    def _input_qss(self) -> str:
        pal = _full_pal(self._pal_fn)
        pri = pal.get("PRI", "#00d4ff")
        txt = pal.get("TEXT", "#cceeff")
        return (
            f"QLineEdit {{ background: rgba(6, 16, 28, 200); color: {txt}; "
            f"border: 1px solid rgba(0, 200, 240, 110); border-radius: 3px; "
            f"font-family: 'Courier New'; font-size: 9px; padding: 3px 6px; selection-background-color: {pri}; }}"
        )

    def _list_qss(self) -> str:
        pal = _full_pal(self._pal_fn)
        txt = pal.get("TEXT", "#cceeff")
        return (
            f"QListWidget {{ background: rgba(4, 12, 22, 170); color: {txt}; "
            "border: 1px solid rgba(0, 180, 230, 85); border-radius: 3px; "
            "font-family: 'Courier New'; font-size: 9px; padding: 3px; }}"
        )

    def _sync_tab_styles(self, active_key: str) -> None:
        for k, b in self._tab_btns.items():
            b.setStyleSheet(self._btn_qss(active=(k == active_key)))

    def _build_ui(self) -> None:
        lay = self.body_layout()

        # Security + latency telemetry header strip
        top = QHBoxLayout()
        self._sec_banner = QLabel("SEC: CREATOR")
        self._sec_banner.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        self._lat_banner = QLabel("⚡ LATENCY READY")
        self._lat_banner.setFont(QFont("Courier New", 8))
        top.addWidget(self._sec_banner, 1)
        top.addWidget(self._lat_banner, 0)
        lay.addLayout(top)

        # Navigation tabs
        bar = QHBoxLayout()
        bar.setSpacing(3)
        for idx, (key, label) in enumerate(_OPS_TABS):
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self.select_tab(k))
            bar.addWidget(b)
            self._tab_btns[key] = b
            self._tab_index[key] = idx
        lay.addLayout(bar)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_calls_tab())
        self._stack.addWidget(self._build_memory_tab())
        self._stack.addWidget(self._build_control_tab())
        self._stack.addWidget(self._build_social_tab())
        self._stack.addWidget(self._build_sales_tab())
        self._stack.addWidget(self._build_autopilot_tab())
        lay.addWidget(self._stack, 1)

        self._status_lbl = QLabel("OPS.06 READY | d.23.57.v | Pi-Dell 2.2 | sys.knot.5.2/v")
        self._status_lbl.setFont(QFont("Courier New", 8))
        lay.addWidget(self._status_lbl)

    def _run_bg(self, tag: str, fn: Callable[[], str]) -> None:
        self._status_lbl.setText(f"[{tag.upper()}] running...")

        def _worker():
            try:
                msg = str(fn() or "Done.")
            except Exception as e:
                msg = f"Error: {e}"
            self._bg_done_sig.emit(tag, msg)

        threading.Thread(target=_worker, daemon=True, name=f"HoloOps_{tag}").start()

    def _on_bg_done(self, tag: str, msg: str) -> None:
        short = msg.replace("\n", " | ")[:140]
        self._status_lbl.setText(f"[{tag.upper()}] {short}")
        self._logger(f"[OPS:{tag}] {short}")
        self.refresh_active_tab()

    # ── Tab builders ──────────────────────────────────────────────────────────

    def _build_calls_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(4)

        self._call_hw_lbl = QLabel("ADB/HFP Preflight: checking...")
        self._call_hw_lbl.setFont(QFont("Courier New", 8))
        self._call_hw_lbl.setWordWrap(True)
        lay.addWidget(self._call_hw_lbl)

        row1 = QHBoxLayout()
        self._call_transport_cb = QComboBox()
        for code, lbl in (
            ("auto", "AUTO"),
            ("sip_voip", "SIP iPhone ($0)"),
            ("api_ws", "WS API ($0)"),
            ("iphone_phonelink_hfp", "iPhone eSIM HFP"),
            ("android_adb_hfp", "Android ADB HFP"),
        ):
            self._call_transport_cb.addItem(lbl, code)
        self._call_transport_cb.setStyleSheet(
            "QComboBox { background: rgba(6, 16, 28, 200); color: #cceeff; "
            "border: 1px solid rgba(0, 200, 240, 110); border-radius: 3px; "
            "font-family: 'Courier New'; font-size: 9px; padding: 3px 5px; min-width: 112px; }"
        )
        self._call_target_in = QLineEdit()
        self._call_target_in.setPlaceholderText("Boss, +91..., or sip:...")
        self._call_target_in.setStyleSheet(self._input_qss())
        self._call_msg_in = QLineEdit()
        self._call_msg_in.setPlaceholderText("Optional update / relay message...")
        self._call_msg_in.setStyleSheet(self._input_qss())
        b_sip_cfg = QPushButton("SETUP")
        b_sip_cfg.setStyleSheet(self._btn_qss())
        b_sip_cfg.clicked.connect(self._show_sip_setup_dialog)
        row1.addWidget(self._call_transport_cb)
        row1.addWidget(self._call_target_in, 1)
        row1.addWidget(self._call_msg_in, 2)
        row1.addWidget(b_sip_cfg)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        for label, cb, dng in (
            ("PREFLIGHT", lambda: self._run_bg("calls", self._act_call_preflight), False),
            ("CALL BOSS", lambda: self._run_bg("calls", lambda: self._act_place_call("boss_checkin")), False),
            ("MAIL ALERT", lambda: self._run_bg("calls", self._act_call_mail_check), False),
            ("RELAY MSG", lambda: self._run_bg("calls", lambda: self._act_place_call("third_party_relay")), False),
            ("HANGUP", lambda: self._run_bg("calls", self._act_hangup), True),
        ):
            b = QPushButton(label)
            b.setStyleSheet(self._btn_qss(danger=dng))
            b.clicked.connect(cb)
            row2.addWidget(b)
        lay.addLayout(row2)

        self._call_list = QListWidget()
        self._call_list.setStyleSheet(self._list_qss())
        lay.addWidget(self._call_list, 1)
        return w

    def _build_memory_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(4)

        row = QHBoxLayout()
        self._mem_q_in = QLineEdit()
        self._mem_q_in.setPlaceholderText("Search consolidated persistent facts...")
        self._mem_q_in.setStyleSheet(self._input_qss())
        self._mem_q_in.textChanged.connect(lambda _t: self._refresh_memory_tab())
        b_pin = QPushButton("PIN SELECTED")
        b_pin.setStyleSheet(self._btn_qss())
        b_pin.clicked.connect(self._act_pin_selected_fact)
        b_ref = QPushButton("REFRESH")
        b_ref.setStyleSheet(self._btn_qss())
        b_ref.clicked.connect(self._refresh_memory_tab)
        row.addWidget(self._mem_q_in, 1)
        row.addWidget(b_pin)
        row.addWidget(b_ref)
        lay.addLayout(row)

        self._mem_list = QListWidget()
        self._mem_list.setStyleSheet(self._list_qss())
        lay.addWidget(self._mem_list, 1)
        return w

    def _build_control_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(4)

        row = QHBoxLayout()
        self._ctrl_goal_in = QLineEdit()
        self._ctrl_goal_in.setPlaceholderText("Autonomous desktop goal e.g. 'Open Notepad and write notes'...")
        self._ctrl_goal_in.setStyleSheet(self._input_qss())
        b_insp = QPushButton("INSPECT UIA")
        b_insp.setStyleSheet(self._btn_qss())
        b_insp.clicked.connect(lambda: self._run_bg("control", self._act_inspect_ui))
        b_run = QPushButton("RUN TASK")
        b_run.setStyleSheet(self._btn_qss())
        b_run.clicked.connect(lambda: self._run_bg("control", self._act_run_desktop_task))
        b_stop = QPushButton("ABORT")
        b_stop.setStyleSheet(self._btn_qss(danger=True))
        b_stop.clicked.connect(lambda: self._run_bg("control", self._act_abort_desktop))
        row.addWidget(self._ctrl_goal_in, 1)
        row.addWidget(b_insp)
        row.addWidget(b_run)
        row.addWidget(b_stop)
        lay.addLayout(row)

        self._ctrl_list = QListWidget()
        self._ctrl_list.setStyleSheet(self._list_qss())
        lay.addWidget(self._ctrl_list, 1)
        return w

    def _build_social_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(4)

        self._soc_perf_lbl = QLabel("Social Metrics: checking...")
        self._soc_perf_lbl.setFont(QFont("Courier New", 8))
        self._soc_perf_lbl.setWordWrap(True)
        lay.addWidget(self._soc_perf_lbl)

        row1 = QHBoxLayout()
        self._soc_plat_in = QLineEdit("linkedin")
        self._soc_plat_in.setFixedWidth(92)
        self._soc_plat_in.setStyleSheet(self._input_qss())
        self._soc_cap_in = QLineEdit()
        self._soc_cap_in.setPlaceholderText("Post caption / campaign title across IG, FB, LI, X, YT...")
        self._soc_cap_in.setStyleSheet(self._input_qss())
        row1.addWidget(self._soc_plat_in)
        row1.addWidget(self._soc_cap_in, 1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        for label, cb in (
            ("SCHEDULE", lambda: self._run_bg("social", self._act_soc_schedule)),
            ("PLAN CAMPAIGN", lambda: self._run_bg("social", self._act_soc_plan)),
            ("PUBLISH SELECTED", lambda: self._run_bg("social", self._act_soc_publish)),
            ("REFRESH", lambda: self._refresh_social_tab()),
        ):
            b = QPushButton(label)
            b.setStyleSheet(self._btn_qss())
            b.clicked.connect(cb)
            row2.addWidget(b)
        lay.addLayout(row2)

        self._soc_list = QListWidget()
        self._soc_list.setStyleSheet(self._list_qss())
        lay.addWidget(self._soc_list, 1)
        return w

    def _build_sales_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(4)

        self._sales_kpi_lbl = QLabel("Sales Summary: checking...")
        self._sales_kpi_lbl.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        self._sales_kpi_lbl.setWordWrap(True)
        lay.addWidget(self._sales_kpi_lbl)

        self._sales_chart = _SalesSparklineChart(self._pal_fn, parent=w)
        lay.addWidget(self._sales_chart)

        row = QHBoxLayout()
        self._sales_path_in = QLineEdit()
        self._sales_path_in.setPlaceholderText("Optional ledger CSV/XLSX/JSON path (or amount e.g. 250)...")
        self._sales_path_in.setStyleSheet(self._input_qss())
        b_ing = QPushButton("INGEST / RECORD")
        b_ing.setStyleSheet(self._btn_qss())
        b_ing.clicked.connect(lambda: self._run_bg("sales", self._act_sales_ingest))
        b_gmail = QPushButton("GMAIL SYNC")
        b_gmail.setStyleSheet(self._btn_qss())
        b_gmail.clicked.connect(lambda: self._run_bg("sales", self._act_sales_gmail))
        row.addWidget(self._sales_path_in, 1)
        row.addWidget(b_ing)
        row.addWidget(b_gmail)
        lay.addLayout(row)

        self._sales_list = QListWidget()
        self._sales_list.setStyleSheet(self._list_qss())
        lay.addWidget(self._sales_list, 1)
        return w

    def _build_autopilot_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(4)

        self._auto_pres_lbl = QLabel("Presence: checking...")
        self._auto_pres_lbl.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        lay.addWidget(self._auto_pres_lbl)

        row = QHBoxLayout()
        self._auto_title_in = QLineEdit()
        self._auto_title_in.setPlaceholderText("Workflow goal e.g. 'Research AI edge robotics & draft brief'...")
        self._auto_title_in.setStyleSheet(self._input_qss())
        b_q = QPushButton("QUEUE")
        b_q.setStyleSheet(self._btn_qss())
        b_q.clicked.connect(lambda: self._run_bg("autopilot", self._act_wf_queue))
        b_run = QPushButton("RUN SELECTED")
        b_run.setStyleSheet(self._btn_qss())
        b_run.clicked.connect(lambda: self._run_bg("autopilot", self._act_wf_run))
        b_app = QPushButton("APPROVE HOLD")
        b_app.setStyleSheet(self._btn_qss())
        b_app.clicked.connect(lambda: self._run_bg("autopilot", self._act_wf_approve))
        row.addWidget(self._auto_title_in, 1)
        row.addWidget(b_q)
        row.addWidget(b_run)
        row.addWidget(b_app)
        lay.addLayout(row)

        self._auto_list = QListWidget()
        self._auto_list.setStyleSheet(self._list_qss())
        lay.addWidget(self._auto_list, 1)
        return w

    # ── Refreshers & Action callbacks ─────────────────────────────────────────

    def refresh_active_tab(self) -> None:
        pal = _full_pal(self._pal_fn)
        mode = self._sec_mode().upper()
        self._sec_banner.setText(f"SEC: {mode}")
        self._sec_banner.setStyleSheet(
            f"color: {pal.get('PRI','#00d4ff') if self._is_creator_visible() else '#ff6688'};"
        )
        try:
            from core.latency_tracker import get_latency_tracker
            badge = get_latency_tracker().badge_text()
            self._lat_banner.setText(f"⚡ {badge}" if badge else "⚡ FAST MODE ACTIVE")
            self._lat_banner.setStyleSheet(f"color: {pal.get('GREEN','#44ffaa')};")
        except Exception:
            pass

        idx = self._stack.currentIndex()
        if idx == 0:
            self._refresh_calls_tab()
        elif idx == 1:
            self._refresh_memory_tab()
        elif idx == 2:
            self._refresh_control_tab()
        elif idx == 3:
            self._refresh_social_tab()
        elif idx == 4:
            self._refresh_sales_tab()
        elif idx == 5:
            self._refresh_autopilot_tab()

    def _refresh_calls_tab(self) -> None:
        self._call_list.clear()
        if not self._is_creator_visible():
            self._call_hw_lbl.setText("LOCKED — Creator 3D Face + Voice required for Telephony.")
            return
        from actions.phone_call import phone_call, preflight_all_transports
        st = preflight_all_transports()
        sip = st["sip_voip"]
        ws = st["api_ws"]
        iph = st["iphone_phonelink_hfp"]
        adb = st["android_adb_hfp"]
        summary = (
            f"SIP={'READY' if sip['ready'] else 'UNSET'} | "
            f"WS_API={'READY' if ws['ready'] else 'OFF'} | "
            f"iPhone_HFP={'READY' if iph['ready'] else 'UNPAIRED'} | "
            f"Android_ADB={'READY' if adb['ready'] else 'NO_SIM/OFFLINE'}"
        )
        self._call_hw_lbl.setText(summary)
        hist = phone_call({"action": "history"}, security_manager=self._sec)
        for line in hist.splitlines():
            self._call_list.addItem(line)

    def _refresh_memory_tab(self) -> None:
        self._mem_list.clear()
        if not self._is_creator_visible():
            self._mem_list.addItem("Creator private memory redacted under Normal/Locked mode.")
            return
        from core.memory_consolidator import MemoryConsolidator
        rows = MemoryConsolidator(sync_postgres=False).list_facts(
            security_mode=self._sec_mode(),
            query=self._mem_q_in.text().strip(),
        )
        if not rows:
            self._mem_list.addItem("No matching consolidated facts yet.")
            return
        for r in rows[:45]:
            pin = "★ " if r["pinned"] else ""
            it = QListWidgetItem(f"{pin}[{r['category']}] {r['key']} = {r['value']} ({r['updated']})")
            it.setData(Qt.ItemDataRole.UserRole, (r["category"], r["key"], r["pinned"]))
            self._mem_list.addItem(it)

    def _refresh_control_tab(self) -> None:
        self._ctrl_list.clear()
        if not self._is_creator_visible():
            self._ctrl_list.addItem("Desktop automation restricted to Creator.")
            return
        from core.desktop_agent import list_recent_runs
        runs = list_recent_runs(6)
        if not runs:
            self._ctrl_list.addItem("No recent autonomous desktop runs. Enter a goal above or click INSPECT UIA.")
            return
        for run in runs:
            self._ctrl_list.addItem(f"▸ {run['goal']} — {run.get('summary', run['status'])}")
            for st in (run.get("steps") or [])[-8:]:
                mark = "✓" if st.get("verified") else "•"
                self._ctrl_list.addItem(f"   {mark} #{st.get('step','?')} {st.get('action')} {st.get('detail','')[:70]}")

    def _refresh_social_tab(self) -> None:
        self._soc_list.clear()
        if not self._is_creator_visible():
            self._soc_perf_lbl.setText("LOCKED — Social Workspace requires Creator verification.")
            return
        from cognitive_engine.social.engine import SocialMediaEngine
        eng = SocialMediaEngine(sync_postgres=False)
        perf = eng.performance_summary()
        self._soc_perf_lbl.setText(str(perf.get("summary") or "No metrics yet."))
        posts = eng.list_posts(limit=25)
        if not posts:
            self._soc_list.addItem("No scheduled social posts yet. Enter caption above & click SCHEDULE or PLAN CAMPAIGN.")
            return
        for p in posts:
            it = QListWidgetItem(f"[{p['platform'].upper()}] ({p['status']}) {p['title'][:45]} @ {p.get('scheduled_for') or 'draft'}")
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self._soc_list.addItem(it)

    def _refresh_sales_tab(self) -> None:
        self._sales_list.clear()
        if not self._is_creator_visible():
            self._sales_kpi_lbl.setText("LOCKED — Financial & Sales Analytics require Creator verification.")
            self._sales_chart.set_series([], [])
            return
        from cognitive_engine.sales.engine import SalesIntelligenceEngine
        out = SalesIntelligenceEngine(sync_postgres=False).generate_insights(persist=False)
        self._sales_kpi_lbl.setText(str(out.get("summary") or "No sales records."))
        self._sales_chart.set_series(out.get("daily_series") or [], out.get("anomalies") or [])
        for ins in (out.get("insights") or []):
            self._sales_list.addItem(f"[{ins['severity'].upper()}] {ins['headline']}")
        if not out.get("has_data"):
            self._sales_list.addItem("Enter a CSV/XLSX/JSON path or numeric sale amount above to record deals.")

    def _refresh_autopilot_tab(self) -> None:
        self._auto_list.clear()
        if not self._is_creator_visible():
            self._auto_pres_lbl.setText("LOCKED — Unattended Workflows require Creator verification.")
            return
        from cognitive_engine.workflows.engine import AutonomousWorkflowEngine
        eng = AutonomousWorkflowEngine(sync_postgres=False)
        pres = eng._presence.snapshot(security_manager=self._sec, check_camera=False)
        self._auto_pres_lbl.setText(
            f"PRESENCE: {'AWAY' if pres['away'] else 'CREATOR ACTIVE'} | Idle: {pres['idle_seconds']}s | {pres['reason']}"
        )
        jobs = eng.list_jobs(limit=20)
        if not jobs:
            self._auto_list.addItem("No autonomous workflow jobs queued.")
            return
        for j in jobs:
            it = QListWidgetItem(f"[{j['status'].upper()}] ({j['workflow_type']}) {j['title'][:52]}")
            it.setData(Qt.ItemDataRole.UserRole, j["id"])
            self._auto_list.addItem(it)

    # ── UI Action Runners ─────────────────────────────────────────────────────

    def _act_call_preflight(self) -> str:
        from actions.phone_call import phone_call
        return phone_call({"action": "preflight"}, security_manager=self._sec)

    def _act_call_mail_check(self) -> str:
        from actions.phone_call import phone_call
        return phone_call({"action": "check_mail_and_prepare"}, security_manager=self._sec)

    def _show_sip_setup_dialog(self) -> None:
        if not self._is_creator_visible():
            self._status_lbl.setText("[CALLS] Creator verification required to configure telephony.")
            return
        from core.telephony.audio_utils import load_telephony_config
        from actions.phone_call import phone_call

        cfg = load_telephony_config()
        dlg = QDialog(self)
        dlg.setWindowTitle("P.A.I. Zero-Cost iPhone Call Setup (SIP / WS / Phone Link)")
        dlg.setStyleSheet(
            "QDialog { background: #071220; color: #cceeff; font-family: 'Courier New'; }"
            "QLabel { color: #9ad8f0; font-size: 10px; }"
            "QLineEdit { background: #040b14; color: #eef9ff; border: 1px solid #00aacc; padding: 4px; }"
        )
        form = QFormLayout(dlg)
        ed_srv = QLineEdit(str(cfg.get("sip_server") or "sip.linphone.org"))
        ed_usr = QLineEdit(str(cfg.get("sip_username") or ""))
        ed_pwd = QLineEdit(str(cfg.get("sip_password") or ""))
        ed_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        ed_tgt = QLineEdit(str(cfg.get("sip_default_target") or ""))
        ed_tgt.setClearButtonEnabled(True)
        ed_tgt.setPlaceholderText("sip:your_iphone@sip.linphone.org")
        ed_ntfy = QLineEdit(str(cfg.get("ntfy_topic") or ""))
        ed_ntfy.setPlaceholderText("Optional free ntfy.sh topic for iPhone push ring")
        ed_pub = QLineEdit(str(cfg.get("ws_public_url") or ""))
        ed_pub.setPlaceholderText("Optional Tailscale / Cloudflare https://... URL")
        ed_iph = QLineEdit(str(cfg.get("iphone_hfp_name") or ""))
        ed_iph.setPlaceholderText("Optional custom iPhone Bluetooth name")

        form.addRow("SIP Server ($0 Linphone):", ed_srv)
        form.addRow("PAI SIP Username:", ed_usr)
        form.addRow("PAI SIP Password:", ed_pwd)
        form.addRow("iPhone Target SIP URI:", ed_tgt)
        form.addRow("ntfy.sh Push Topic:", ed_ntfy)
        form.addRow("Public WSS Base URL:", ed_pub)
        form.addRow("iPhone BT Name Hint:", ed_iph)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            msg = phone_call({
                "action": "configure_transport",
                "default_transport": str(self._call_transport_cb.currentData() or "auto"),
                "sip_server": ed_srv.text().strip(),
                "sip_domain": ed_srv.text().strip(),
                "sip_username": ed_usr.text().strip(),
                "sip_password": ed_pwd.text(),
                "sip_default_target": ed_tgt.text().strip(),
                "ntfy_topic": ed_ntfy.text().strip(),
                "ws_public_url": ed_pub.text().strip(),
                "iphone_hfp_name": ed_iph.text().strip(),
            }, security_manager=self._sec)
            self._status_lbl.setText(f"[CALLS] {msg[:135]}")
            self._refresh_calls_tab()

    def _act_place_call(self, scenario: str) -> str:
        from actions.phone_call import phone_call
        target = self._call_target_in.text().strip() or "boss"
        msg = self._call_msg_in.text().strip()
        tr_code = str(self._call_transport_cb.currentData() or "auto")
        return phone_call({
            "action": "place_call",
            "transport": tr_code,
            "contact_name": target,
            "scenario": scenario,
            "project_update": msg,
            "user_message": msg,
        }, security_manager=self._sec)

    def _act_hangup(self) -> str:
        from actions.phone_call import phone_call
        return phone_call({"action": "hangup"}, security_manager=self._sec)

    def _act_pin_selected_fact(self) -> None:
        item = self._mem_list.currentItem()
        if not item:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data:
            return
        cat, key, cur_pin = data
        from core.memory_consolidator import MemoryConsolidator
        msg = MemoryConsolidator(sync_postgres=False).pin_fact(key, category=cat, pinned=not cur_pin, security_mode=self._sec_mode())
        self._status_lbl.setText(msg)
        self._refresh_memory_tab()

    def _act_inspect_ui(self) -> str:
        from actions.computer_control import computer_control
        return computer_control({"action": "inspect_ui"}, security_manager=self._sec)

    def _act_run_desktop_task(self) -> str:
        from actions.computer_control import computer_control
        goal = self._ctrl_goal_in.text().strip()
        if not goal:
            return "Enter a desktop automation goal first."
        return computer_control({"action": "run_task", "goal": goal}, security_manager=self._sec)

    def _act_abort_desktop(self) -> str:
        from core.desktop_agent import abort_desktop_agent
        return abort_desktop_agent()

    def _act_soc_schedule(self) -> str:
        from actions.social_manager import social_manager
        cap = self._soc_cap_in.text().strip() or "P.A.I. engineering update"
        plat = self._soc_plat_in.text().strip() or "linkedin"
        return social_manager({"action": "schedule_post", "platform": plat, "caption": cap}, security_manager=self._sec)

    def _act_soc_plan(self) -> str:
        from actions.social_manager import social_manager
        goal = self._soc_cap_in.text().strip() or "Product update highlights"
        return social_manager({"action": "plan_campaign", "campaign_name": goal[:40], "goal": goal}, security_manager=self._sec)

    def _act_soc_publish(self) -> str:
        item = self._soc_list.currentItem()
        if not item:
            return "Select a post row first."
        pid = item.data(Qt.ItemDataRole.UserRole)
        if not pid:
            return "Select a valid post item."
        from actions.social_manager import social_manager
        return social_manager({"action": "publish_post", "post_id": str(pid)}, security_manager=self._sec)

    def _act_sales_ingest(self) -> str:
        from actions.sales_tracker import sales_tracker
        val = self._sales_path_in.text().strip()
        if not val:
            return "Enter a CSV/XLSX/JSON file path or sale amount."
        try:
            amt = float(val)
            return sales_tracker({"action": "record_sale", "amount": amt, "product": "Manual Entry"}, security_manager=self._sec)
        except ValueError:
            return sales_tracker({"action": "ingest_file", "file_path": val}, security_manager=self._sec)

    def _act_sales_gmail(self) -> str:
        from actions.sales_tracker import sales_tracker
        return sales_tracker({"action": "sync_gmail"}, security_manager=self._sec)

    def _act_wf_queue(self) -> str:
        from actions.autonomous_workflows import autonomous_workflows
        title = self._auto_title_in.text().strip() or "Autonomous Research Brief"
        return autonomous_workflows({"action": "enqueue", "title": title, "topic": title}, security_manager=self._sec)

    def _act_wf_run(self) -> str:
        item = self._auto_list.currentItem()
        if not item:
            return "Select a queued workflow first."
        jid = item.data(Qt.ItemDataRole.UserRole)
        if not jid:
            return "Select a valid workflow row."
        from actions.autonomous_workflows import autonomous_workflows
        return autonomous_workflows({"action": "run_now", "job_id": str(jid), "force": True}, security_manager=self._sec)

    def _act_wf_approve(self) -> str:
        item = self._auto_list.currentItem()
        if not item:
            return "Select an awaiting_approval workflow first."
        jid = item.data(Qt.ItemDataRole.UserRole)
        if not jid:
            return "Select a valid workflow row."
        from actions.autonomous_workflows import autonomous_workflows
        return autonomous_workflows({"action": "approve", "job_id": str(jid)}, security_manager=self._sec)
