"""Native PyQt6 Stark Holographic Sovereign Command Deck (C1-C4 unified widget)."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core import confirm
from core.holo_widgets import HoloFloatWidget, _default_palette, _full_pal

_CREATOR_VISIBLE = frozenset({"creator", "creator_pending_voice", "unconfigured"})
_CREATOR_STRICT = frozenset({"creator", "unconfigured"})
_TAB_INDEX = {"cognition": 0, "iot": 1, "tactical": 2, "physical": 3}


class HoloSovereignWidget(HoloFloatWidget):
    """Floating Stark holographic panel uniting C1 Cognition, C2 IoT, C3 Tactical & C4 Physical CV."""

    _async_done_sig = pyqtSignal(str, object)

    def __init__(
        self,
        palette_fn: Callable[[], dict[str, str]] | None = None,
        parent: QWidget | None = None,
        logger_cb: Callable[[str], None] | None = None,
        security_manager=None,
    ):
        super().__init__(
            "SOVEREIGN COGNITIVE DECK",
            palette_fn=palette_fn,
            parent=parent,
            resizable=True,
            code_tag="SOV.05",
        )
        self._min_resize = QSize(560, 440)
        self._logger_cb = logger_cb or (lambda _m: None)
        self._security_manager = security_manager
        self._cognition_fn: Callable[[], Any] | None = None
        self._iot_fn: Callable[[], Any] | None = None
        self._tactical_fn: Callable[[], Any] | None = None
        self._physical_fn: Callable[[], Any] | None = None
        self._last_scene_image: Path | None = None
        self.resize(650, 500)

        self._async_done_sig.connect(self._on_async_done)

        bl = self.body_layout()
        bl.setSpacing(6)

        # ── Top safety + security tier ribbon ────────────────────────────────
        ribbon = QHBoxLayout()
        ribbon.setSpacing(6)
        self._sec_pill = QLabel("SEC: NORMAL")
        self._sec_pill.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
        self._sec_pill.setStyleSheet(
            "color: #00d4ff; background: rgba(0, 32, 48, 175); "
            "border: 1px solid #007a99; padding: 3px 8px; border-radius: 2px;"
        )
        ribbon.addWidget(self._sec_pill)

        ribbon.addStretch(1)

        self._refresh_btn = self._mk_btn("REFRESH", accent="#00d4ff")
        self._refresh_btn.clicked.connect(self.refresh_active_tab)
        ribbon.addWidget(self._refresh_btn)

        # Emergency Stop is ALWAYS enabled regardless of biometric tier
        self._estop_btn = self._mk_btn("EMERGENCY STOP", accent="#ff3355", bg="rgba(75, 10, 20, 205)")
        self._estop_btn.clicked.connect(self._trigger_estop)
        ribbon.addWidget(self._estop_btn)
        bl.addLayout(ribbon)

        # ── Tab switcher row ─────────────────────────────────────────────────
        tab_row = QHBoxLayout()
        tab_row.setSpacing(4)
        self._tab_btns: list[QPushButton] = []
        for idx, (lbl, key) in enumerate((
            ("COGNITION [C1]", "cognition"),
            ("IOT HUB [C2]", "iot"),
            ("TACTICAL [C3]", "tactical"),
            ("PHYSICAL CV [C4]", "physical"),
        )):
            b = self._mk_btn(lbl, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.select_tab(k))
            self._tab_btns.append(b)
            tab_row.addWidget(b, 1)
        bl.addLayout(tab_row)

        self._stack = QStackedWidget()
        self._stack.setStyleSheet("background: transparent;")
        self._stack.addWidget(self._build_cognition_page())
        self._stack.addWidget(self._build_iot_page())
        self._stack.addWidget(self._build_tactical_page())
        self._stack.addWidget(self._build_physical_page())
        bl.addWidget(self._stack, 1)

        self._status_bar = QLabel("Native holographic deck ready — zero localhost HTML required.")
        self._status_bar.setFont(QFont("Consolas", 7))
        self._status_bar.setStyleSheet("color: #6ebcd8; background: transparent;")
        bl.addWidget(self._status_bar)

        self.select_tab("cognition")
        self.hide()

    # ── Binding & Dependency Injection ────────────────────────────────────────

    def set_security_manager(self, security_manager) -> None:
        self._security_manager = security_manager
        if self.isVisible():
            self.refresh_active_tab()

    def bind_engines(
        self,
        *,
        cognition_fn: Callable[[], Any] | None = None,
        iot_fn: Callable[[], Any] | None = None,
        tactical_fn: Callable[[], Any] | None = None,
        physical_fn: Callable[[], Any] | None = None,
    ) -> None:
        if cognition_fn is not None:
            self._cognition_fn = cognition_fn
        if iot_fn is not None:
            self._iot_fn = iot_fn
        if tactical_fn is not None:
            self._tactical_fn = tactical_fn
        if physical_fn is not None:
            self._physical_fn = physical_fn

    def _sec_mode(self) -> str:
        return getattr(self._security_manager, "mode", "normal") if self._security_manager is not None else "normal"

    def _get_cog(self):
        if self._cognition_fn is not None:
            return self._cognition_fn()
        from cognitive_engine.cognition.cognition_service import get_cognition_service
        return get_cognition_service()

    def _get_iot(self):
        if self._iot_fn is not None:
            return self._iot_fn()
        from cognitive_engine.iot.hub import get_iot_hub
        return get_iot_hub()

    def _get_tac(self):
        if self._tactical_fn is not None:
            return self._tactical_fn()
        from cognitive_engine.tactical.engine import get_tactical_engine
        return get_tactical_engine()

    def _get_phys(self):
        if self._physical_fn is not None:
            return self._physical_fn()
        from cognitive_engine.physical.engine import get_physical_engine
        return get_physical_engine()

    # ── Styling Helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _mk_btn(txt: str, *, accent: str = "#009dc8", bg: str = "rgba(0, 28, 44, 178)", checkable: bool = False) -> QPushButton:
        b = QPushButton(txt)
        b.setCheckable(checkable)
        b.setFixedHeight(25)
        b.setFont(QFont("Bahnschrift", 7, QFont.Weight.Bold))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton {{ background: {bg}; color: #d4f2ff; border: 1px solid {accent}; "
            f"border-radius: 2px; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: #ffb347; color: #ffb347; }}"
            f"QPushButton:checked {{ background: rgba(0, 75, 110, 210); border-color: #00f0ff; color: #ffffff; }}"
        )
        return b

    @staticmethod
    def _mk_input(ph: str) -> QLineEdit:
        inp = QLineEdit()
        inp.setPlaceholderText(ph)
        inp.setFixedHeight(24)
        inp.setFont(QFont("Bahnschrift", 8))
        inp.setStyleSheet(
            "QLineEdit { background: rgba(0, 16, 28, 180); color: #e8f8ff; "
            "border: 1px solid #007a99; border-radius: 2px; padding: 0 6px; }"
        )
        return inp

    @staticmethod
    def _mk_list() -> QListWidget:
        lw = QListWidget()
        lw.setFont(QFont("Consolas", 8))
        lw.setStyleSheet(
            "QListWidget { background: rgba(2, 12, 22, 175); color: #cceeff; "
            "border: 1px solid #0a3f56; border-radius: 2px; padding: 3px; }"
            "QListWidget::item:selected { background: rgba(0, 95, 135, 170); color: #ffffff; }"
        )
        return lw

    # ── Page Builders ─────────────────────────────────────────────────────────

    def _build_cognition_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(6)

        self._cog_empathy_lbl = QLabel("Empathy: awaiting observation…")
        self._cog_empathy_lbl.setWordWrap(True)
        self._cog_empathy_lbl.setFont(QFont("Consolas", 8))
        self._cog_empathy_lbl.setStyleSheet("color: #00ff9d; background: rgba(0, 25, 36, 150); padding: 5px; border: 1px solid #0a3f56;")
        lay.addWidget(self._cog_empathy_lbl)

        g_row = QHBoxLayout()
        self._goal_in = self._mk_input("Pin ongoing Creator goal…")
        self._goal_pin_btn = self._mk_btn("+ PIN GOAL")
        self._goal_pin_btn.clicked.connect(self._on_pin_goal)
        self._goal_done_btn = self._mk_btn("COMPLETE")
        self._goal_done_btn.clicked.connect(self._on_complete_goal)
        g_row.addWidget(self._goal_in, 1)
        g_row.addWidget(self._goal_pin_btn)
        g_row.addWidget(self._goal_done_btn)
        lay.addLayout(g_row)

        self._goal_list = self._mk_list()
        self._goal_list.setMaximumHeight(95)
        lay.addWidget(self._goal_list)

        r_row = QHBoxLayout()
        self._recall_in = self._mk_input("Search perpetual episodic memory & facts (TF-IDF)…")
        self._recall_in.returnPressed.connect(self._on_recall_search)
        self._recall_btn = self._mk_btn("RECALL")
        self._recall_btn.clicked.connect(self._on_recall_search)
        r_row.addWidget(self._recall_in, 1)
        r_row.addWidget(self._recall_btn)
        lay.addLayout(r_row)

        self._recall_out = QTextEdit()
        self._recall_out.setReadOnly(True)
        self._recall_out.setFont(QFont("Consolas", 8))
        self._recall_out.setStyleSheet(
            "QTextEdit { background: rgba(2, 12, 22, 175); color: #bfe8ff; "
            "border: 1px solid #0a3f56; border-radius: 2px; }"
        )
        lay.addWidget(self._recall_out, 1)
        return w

    def _build_iot_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(6)

        self._iot_summary_lbl = QLabel("IoT Hub: ready")
        self._iot_summary_lbl.setFont(QFont("Consolas", 8))
        self._iot_summary_lbl.setStyleSheet("color: #d4f2ff; background: transparent;")
        lay.addWidget(self._iot_summary_lbl)

        self._iot_list = self._mk_list()
        lay.addWidget(self._iot_list, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(5)
        b_telem = self._mk_btn("TELEMETRY")
        b_telem.clicked.connect(self._on_iot_telemetry)
        b_on = self._mk_btn("TURN ON", accent="#00ff9d")
        b_on.clicked.connect(lambda: self._on_iot_control("turn_on"))
        b_off = self._mk_btn("TURN OFF", accent="#ffb347")
        b_off.clicked.connect(lambda: self._on_iot_control("turn_off"))
        b_wake = self._mk_btn("WAKE HOST")
        b_wake.clicked.connect(lambda: self._on_iot_control("wake"))
        for b in (b_telem, b_on, b_off, b_wake):
            btn_row.addWidget(b, 1)
        lay.addLayout(btn_row)
        return w

    def _build_tactical_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(6)

        top = QHBoxLayout()
        self._tac_badge = QLabel("Telemetry Status: --")
        self._tac_badge.setWordWrap(True)
        self._tac_badge.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
        self._tac_badge.setStyleSheet("color: #00d4ff; background: rgba(0, 25, 36, 150); padding: 5px; border: 1px solid #0a3f56;")
        top.addWidget(self._tac_badge, 1)

        scan_btn = self._mk_btn("SCAN TELEMETRY", accent="#ffb347")
        scan_btn.clicked.connect(self._on_tactical_scan)
        top.addWidget(scan_btn)
        lay.addLayout(top)

        self._tac_list = self._mk_list()
        lay.addWidget(self._tac_list, 1)
        return w

    def _build_physical_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(6)

        cv_row = QHBoxLayout()
        b_open = self._mk_btn("ANALYZE FRAME")
        b_open.clicked.connect(self._on_pick_scene_frame)
        self._phys_vlm_chk = QCheckBox("Use Qwen2.5-VL 3B")
        self._phys_vlm_chk.setFont(QFont("Bahnschrift", 8))
        self._phys_vlm_chk.setStyleSheet("color: #bfe8ff; background: transparent;")
        b_clr = self._mk_btn("CLEAR E-STOP", accent="#00ff9d")
        b_clr.clicked.connect(self._on_clear_estop)
        cv_row.addWidget(b_open)
        cv_row.addWidget(self._phys_vlm_chk)
        cv_row.addStretch(1)
        cv_row.addWidget(b_clr)
        lay.addLayout(cv_row)

        mid = QHBoxLayout()
        self._phys_preview_lbl = QLabel("No frame inspected yet.\nClick ANALYZE FRAME.")
        self._phys_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._phys_preview_lbl.setFixedSize(220, 155)
        self._phys_preview_lbl.setFont(QFont("Consolas", 7))
        self._phys_preview_lbl.setStyleSheet(
            "color: #6ebcd8; background: rgba(0, 12, 22, 190); border: 1px solid #0a3f56;"
        )
        mid.addWidget(self._phys_preview_lbl)

        self._phys_list = self._mk_list()
        mid.addWidget(self._phys_list, 1)
        lay.addLayout(mid, 1)
        return w

    # ── Navigation & Sync Refresh ─────────────────────────────────────────────

    def select_tab(self, tab_name: str) -> None:
        key = _TAB_INDEX.get((tab_name or "").strip().lower(), 0)
        self._stack.setCurrentIndex(key)
        for i, btn in enumerate(self._tab_btns):
            btn.setChecked(i == key)
        self.refresh_active_tab()

    def open_tab(self, tab_name: str = "cognition") -> None:
        self.select_tab(tab_name)
        self.show()
        self.raise_()

    def refresh_active_tab(self) -> None:
        mode = self._sec_mode()
        self._sec_pill.setText(f"SEC: {mode.upper()}")
        try:
            st_phys = self._get_phys().status()
            if st_phys.get("e_stop_active"):
                self._estop_btn.setText("E-STOP LATCHED!")
            else:
                self._estop_btn.setText("EMERGENCY STOP")
        except Exception:
            pass

        idx = self._stack.currentIndex()
        if idx == 0:
            self._refresh_cognition(mode)
        elif idx == 1:
            self._refresh_iot(mode)
        elif idx == 2:
            self._refresh_tactical(mode)
        else:
            self._refresh_physical(mode)

    def _refresh_cognition(self, mode: str) -> None:
        if mode == "locked":
            self._cog_empathy_lbl.setText("Access locked: complete 3D face verification.")
            self._goal_list.clear()
            return
        try:
            st = self._get_cog().status(security_mode=mode)
            emp = st["empathy"]
            work = st["working_state"]
            self._cog_empathy_lbl.setText(
                f"Posture: {emp['support_style']} | Tone: {emp['last_user_tone']} | "
                f"Valence: {emp['valence']:+.2f} | Stress: {emp['stress_load']:.2f} | "
                f"Turns: {work['turn_count']}"
            )
            self._goal_list.clear()
            for g in (work.get("active_goals") or []):
                self._goal_list.addItem(g)
            if not (work.get("active_goals") or []):
                msg = "(none pinned)" if mode in _CREATOR_VISIBLE else "(hidden in normal mode)"
                self._goal_list.addItem(msg)
        except Exception as exc:
            self._cog_empathy_lbl.setText(f"Cognition unavailable: {exc}")

    def _refresh_iot(self, mode: str) -> None:
        self._iot_list.clear()
        if mode not in _CREATOR_STRICT:
            self._iot_summary_lbl.setText(
                f"IoT Hub restricted to Creator biometric tier (current mode={mode})."
            )
            return
        try:
            hub = self._get_iot()
            st = hub.status()
            self._iot_summary_lbl.setText(
                f"ZERO_COST={st['zero_cost_mode']} | Devices={st['device_count']} ({st['online_count']} online)"
            )
            for d in hub.list_devices():
                badge = "ON " if d.get("online") else "OFF"
                it = QListWidgetItem(
                    f"[{badge}] {d['name']} ({d['protocol']}) · {d['room']} · state={json.dumps(d.get('state') or {})}"
                )
                it.setData(Qt.ItemDataRole.UserRole, d["device_id"])
                self._iot_list.addItem(it)
            if self._iot_list.count() == 0:
                self._iot_list.addItem("No local/LAN IoT devices registered yet.")
        except Exception as exc:
            self._iot_summary_lbl.setText(f"IoT Hub error: {exc}")

    def _refresh_tactical(self, mode: str) -> None:
        self._tac_list.clear()
        if mode == "locked":
            self._tac_badge.setText("Tactical Intelligence locked until 3D face verification.")
            return
        try:
            br = self._get_tac().generate_briefing(security_mode=mode, persist_pg=False)
            anom = br["anomaly"]
            self._tac_badge.setText(
                f"[{br['status'].upper()}] ML={anom['status']} (samples={anom['sample_count']}/{anom['min_required']})\n{anom['summary']}"
            )
            for rec in (br.get("recommendations") or []):
                self._tac_list.addItem(f"[{rec['priority']}] ({rec['category']}) {rec['detail']}")
            if self._tac_list.count() == 0:
                self._tac_list.addItem("No active tactical alerts or predicted habits yet.")
        except Exception as exc:
            self._tac_badge.setText(f"Tactical error: {exc}")

    def _refresh_physical(self, mode: str) -> None:
        self._phys_list.clear()
        if mode == "locked":
            self._phys_list.addItem("Locked: only [EMERGENCY STOP] is permitted.")
            return
        try:
            eng = self._get_phys()
            st = eng.status()
            self._phys_list.addItem(
                f"SAFETY: E-STOP={'ENGAGED (' + st['e_stop_reason'] + ')' if st['e_stop_active'] else 'CLEAR'} | "
                f"Actuators={st['actuator_count']} ({st['online_count']} online)"
            )
            if mode in _CREATOR_STRICT:
                for a in eng.actuators.list_actuators():
                    self._phys_list.addItem(
                        f"- {a['name']} ({a['protocol']}) max_vel={a['max_velocity_pct']}% limits={list((a.get('joint_limits') or {}).keys())}"
                    )
        except Exception as exc:
            self._phys_list.addItem(f"Physical status error: {exc}")

    # ── Interactive Handlers ──────────────────────────────────────────────────

    def _on_pin_goal(self) -> None:
        mode = self._sec_mode()
        if mode not in _CREATOR_VISIBLE:
            self._status_bar.setText("Pinning goals requires Creator biometric access.")
            return
        txt = self._goal_in.text().strip()
        if txt:
            self._get_cog().episodic.pin_goal(txt)
            self._goal_in.clear()
            self._refresh_cognition(mode)

    def _on_complete_goal(self) -> None:
        mode = self._sec_mode()
        if mode not in _CREATOR_VISIBLE:
            self._status_bar.setText("Completing goals requires Creator biometric access.")
            return
        cur = self._goal_list.currentItem()
        if cur:
            self._get_cog().episodic.complete_goal(cur.text())
            self._refresh_cognition(mode)

    def _on_recall_search(self) -> None:
        mode = self._sec_mode()
        q = self._recall_in.text().strip()
        if not q or mode == "locked":
            return
        res = self._get_cog().recall(
            q, limit=6, security_mode=mode, include_facts=(mode in _CREATOR_VISIBLE)
        )
        self._recall_out.setPlainText(res)

    def _selected_iot_id(self) -> str | None:
        cur = self._iot_list.currentItem()
        if cur is None:
            return None
        return cur.data(Qt.ItemDataRole.UserRole)

    def _on_iot_telemetry(self) -> None:
        mode = self._sec_mode()
        if mode not in _CREATOR_STRICT:
            self._status_bar.setText("IoT Hub requires Creator verification.")
            return
        did = self._selected_iot_id()
        if not did:
            self._status_bar.setText("Select a registered IoT device first.")
            return
        self._status_bar.setText(f"Polling telemetry for '{did}'…")

        def work():
            try:
                res = self._get_iot().query_telemetry(did, security_mode=mode)
                self._async_done_sig.emit("iot", f"[{res.status}] {res.detail}")
            except Exception as exc:
                self._async_done_sig.emit("iot", f"Telemetry error: {exc}")

        threading.Thread(target=work, daemon=True, name="holo-iot-t").start()

    def _on_iot_control(self, command: str) -> None:
        mode = self._sec_mode()
        if mode not in _CREATOR_STRICT:
            self._status_bar.setText("IoT device control requires Creator verification.")
            return
        did = self._selected_iot_id()
        if not did:
            self._status_bar.setText("Select an IoT device first.")
            return
        hub = self._get_iot()
        dev = hub.get_device(did)
        if dev is None:
            return
        needs_conf, reason = hub.requires_human_confirmation(dev, command, {})
        if needs_conf:
            msg = confirm.request(
                key=f"holo_iot:{did}:{command}",
                title=f"IoT {command} on '{dev['name']}'",
                detail=f"{reason} Endpoint: {dev['endpoint']}",
                run=lambda d=did, c=command, m=mode: (
                    lambda r: self._async_done_sig.emit("iot", f"[{r.status}] {r.detail}") or r.detail
                )(hub.execute_command(d, c, {}, security_mode=m, confirmed_by="hud_confirm")),
            )
            self._status_bar.setText(msg)
            return

        def work():
            r = hub.execute_command(did, command, {}, security_mode=mode)
            self._async_done_sig.emit("iot", f"[{r.status}] {r.detail}")

        threading.Thread(target=work, daemon=True, name="holo-iot-c").start()

    def _on_tactical_scan(self) -> None:
        if self._sec_mode() == "locked":
            return
        self._status_bar.setText("Running CPU IsolationForest telemetry scan…")

        def work():
            try:
                _, rep = self._get_tac().record_telemetry(persist_pg=True)
                self._async_done_sig.emit("tactical", f"[{rep.status}] {rep.summary}")
            except Exception as exc:
                self._async_done_sig.emit("tactical", f"Scan error: {exc}")

        threading.Thread(target=work, daemon=True, name="holo-tac").start()

    def _on_pick_scene_frame(self) -> None:
        if self._sec_mode() == "locked":
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Camera or Scene Frame", str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if not path:
            return
        use_vlm = self._phys_vlm_chk.isChecked()
        self._status_bar.setText("Inspecting scene with OpenCV" + (" + Qwen2.5-VL 3B…" if use_vlm else "…"))

        def work():
            try:
                p = Path(path)
                obs = self._get_phys().analyze_scene(
                    p, source="holo_deck", use_vlm=use_vlm, output_dir=p.parent,
                    security_mode=self._sec_mode(),
                )
                self._async_done_sig.emit("physical_cv", obs)
            except Exception as exc:
                self._async_done_sig.emit("physical", f"Scene CV failed: {exc}")

        threading.Thread(target=work, daemon=True, name="holo-cv").start()

    def _trigger_estop(self) -> None:
        mode = self._sec_mode()
        res = self._get_phys().emergency_stop(reason="hud_estop_button", security_mode=mode)
        self._status_bar.setText(f"[ESTOP_ENGAGED] Notified={res['notified']} | Unreachable={res['unreachable']}")
        self._logger_cb(f"SYS: Physical Emergency Stop latched ({res['reason']}).")
        self.refresh_active_tab()

    def _on_clear_estop(self) -> None:
        mode = self._sec_mode()
        if mode not in _CREATOR_STRICT:
            self._status_bar.setText("Clearing E-Stop requires Creator biometric verification.")
            return
        msg = confirm.request(
            key="holo_clear_estop",
            title="Clear Physical Emergency Stop",
            detail="Creator confirmation required to release latched E-stop.",
            run=lambda m=mode: (
                self._get_phys().clear_estop(security_mode=m),
                self._async_done_sig.emit("physical", "Emergency Stop cleared."),
                "Cleared E-Stop.",
            )[-1],
        )
        self._status_bar.setText(msg)

    def _on_async_done(self, tag: str, payload: object) -> None:
        if tag == "physical_cv" and isinstance(payload, dict):
            ann = payload.get("annotated_path") or payload.get("image_path")
            if ann and Path(ann).is_file():
                pix = QPixmap(str(ann)).scaled(
                    self._phys_preview_lbl.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._phys_preview_lbl.setPixmap(pix)
            self._status_bar.setText(f"{payload.get('summary', '')} | objects={payload.get('objects', [])}")
            self.refresh_active_tab()
            return
        self._status_bar.setText(str(payload))
        self.refresh_active_tab()
