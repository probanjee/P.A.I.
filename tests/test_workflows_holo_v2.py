"""Phase 7 tests: Autonomous Workflows, Presence Gate, HoloOpsWidget (OPS.06) & Native PyQt6 Wiring."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QApplication

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.autonomous_workflows import TOOL, autonomous_workflows
from cognitive_engine.workflows.engine import AutonomousWorkflowEngine
from cognitive_engine.workflows.models import AutonomousWorkflowJob, ensure_workflow_tables
from cognitive_engine.workflows.presence import PresenceDetector
from core.holo_ops_widget import HoloOpsWidget
from core.security import SecurityManager
import ui as pai_ui
from visual_engine.config import get_config
from visual_engine.db.session import session_scope

_APP = QApplication.instance() or QApplication([])


class TestPhase7WorkflowsAndHoloOps(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_wf_v2_"))
        self.state_p = self.tmp / "workflow_jobs.json"

    def test_presence_gate_and_dag_with_approval_hold(self):
        self.assertTrue(ensure_workflow_tables())
        pres = PresenceDetector(idle_threshold_s=180.0)
        eng = AutonomousWorkflowEngine(state_path=self.state_p, sync_postgres=True, presence=pres)

        job = eng.enqueue_workflow(
            "Quarterly Competitor Digest",
            topic="Local dual-GPU inference efficiency",
            workflow_type="research_draft",
            require_away=True,
            pending_external_action={"tool": "social_manager", "target": "linkedin"},
        )

        # When Creator is active, deferred!
        with patch.object(pres, "snapshot", return_value={"away": False, "idle_seconds": 5.0, "reason": "creator_active"}):
            defer = eng.execute_job(job["id"], force=False)
        self.assertFalse(defer["ok"])
        self.assertEqual(defer["status"], "deferred_user_present")

        # When Creator leaves the room -> runs Research -> Draft -> Review, then HOLDS outbound action
        with patch.object(pres, "snapshot", return_value={"away": True, "idle_seconds": 240.0, "reason": "idle_240s"}), \
             patch.object(eng, "_stage_research", return_value="Verified finding: local Q4 models save API spend."), \
             patch.object(eng, "_stage_draft", return_value="Executive draft: local GPUs cut external latency by 75%."), \
             patch.object(eng, "_stage_review", return_value="Critique: concise and grounded."):
            ran = eng.execute_job(job["id"], force=False)

        self.assertTrue(ran["ok"])
        self.assertEqual(ran["job"]["status"], "awaiting_approval")
        self.assertEqual(len(ran["job"]["steps"]), 4)

        # Confirm gate required before releasing held job
        with patch("core.confirm.request_draft", return_value={"approved": False, "text": ""}):
            hold = eng.approve_pending_job(job["id"])
        self.assertFalse(hold["ok"])
        self.assertEqual(hold["status"], "confirmation_cancelled")

        with patch("core.confirm.request_draft", return_value={"approved": True, "text": "Approved final draft"}):
            done = eng.approve_pending_job(job["id"])
        self.assertTrue(done["ok"])
        self.assertEqual(done["status"], "completed")

        # Cleanup Postgres row
        with session_scope(get_config().postgres_url) as db:
            row = db.get(AutonomousWorkflowJob, job["id"])
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "completed")
            db.delete(row)

    def test_native_holo_ops_widget_renders_all_tabs_and_redacts_normal_mode(self):
        sm = SecurityManager()
        sm.mode = "creator"

        w = HoloOpsWidget()
        w.set_security_manager(sm)
        w.resize(560, 460)
        w.show()
        for tab in ("calls", "memory", "control", "social", "sales", "autopilot"):
            w.select_tab(tab)
            _APP.processEvents()

        # Verify native QPainter sales sparkline renders without HTML or webviews
        w.select_tab("sales")
        w._sales_chart.set_series(
            [("2027-01-01", 120.0), ("2027-01-02", 240.0), ("2027-01-03", 980.0)],
            anomalies=[{"date": "2027-01-03"}],
        )
        pm = QPixmap(w.size())
        pm.fill(Qt.GlobalColor.transparent)
        w.render(pm)
        self.assertFalse(pm.isNull())

        # Switch to Normal User -> must redact private creator data
        sm.mode = "normal"
        w.select_tab("memory")
        _APP.processEvents()
        self.assertIn("redacted", w._mem_list.item(0).text().lower())
        w.close()

    def test_mainwindow_ops_button_and_zero_html_webbrowser_calls(self):
        face = _PAI_DIR / "core" / "face_model.obj"
        pui = pai_ui.PaiUI(face_path=str(face))
        win = pui._win
        win.show()
        _APP.processEvents()

        with patch("webbrowser.open") as wb_open:
            win._ops_btn.click()
            _APP.processEvents()
            self.assertTrue(win._ops_widget.isVisible())

            pui.open_ops_deck("sales")
            _APP.processEvents()
            self.assertEqual(win._ops_widget._stack.currentIndex(), 4)
            wb_open.assert_not_called()

        win.close()

    def test_action_discovery_all_v2_tools(self):
        from core.action_loader import discover_actions
        ar = discover_actions(_PAI_DIR / "actions", logger=lambda m: None)
        for name in ("phone_call", "computer_control", "social_manager", "sales_tracker", "autonomous_workflows"):
            self.assertTrue(ar.has(name), f"Missing action {name}")
        self.assertEqual(TOOL["security_tier"], "creator")


if __name__ == "__main__":
    unittest.main()
