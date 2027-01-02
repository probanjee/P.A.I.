"""Phase 4 tests: Autonomous Desktop Agent (UIA observation, risk gate, closed-loop steps)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.computer_control import TOOL, computer_control
from core.desktop_agent import (
    AutonomousDesktopAgent,
    inspect_active_ui,
    is_high_risk_step,
    list_visible_windows,
)
from core.security import SecurityManager


class TestPhase4DesktopAgent(unittest.TestCase):

    def test_window_enumeration_and_active_ui_inspection(self):
        wins = list_visible_windows()
        self.assertIsInstance(wins, list)
        obs = inspect_active_ui(max_controls=15, depth=2)
        self.assertIn("foreground", obs)
        self.assertIn("controls", obs)
        self.assertIsInstance(obs["controls"], list)

    def test_high_risk_guard_blocks_unconfirmed_destructive_action(self):
        self.assertTrue(is_high_risk_step({"action": "click_uia", "target": "Delete All Projects"}))
        self.assertTrue(is_high_risk_step({"action": "click_uia", "target": "Submit Payment"}))
        self.assertFalse(is_high_risk_step({"action": "open_app", "target": "notepad"}))

        agent = AutonomousDesktopAgent()
        with patch("core.confirm.request", return_value=False):
            res = agent.run_task(
                "Dangerous test",
                steps=[{"action": "click_uia", "target": "Delete Account"}],
                confirm_risk=True,
            )
        self.assertEqual(res["status"], "cancelled")
        self.assertIn("CONFIRMATION_CANCELLED", res["steps"][0]["detail"])

    def test_security_manager_and_multi_step_trace(self):
        self.assertEqual(TOOL["security_tier"], "creator")
        sm = SecurityManager()
        sm.mode = "normal"
        denied = computer_control({"action": "inspect_ui"}, security_manager=sm)
        self.assertIn("Access denied", denied)

        sm.mode = "creator"
        agent = AutonomousDesktopAgent()
        with patch.object(agent, "_plan_next_step", side_effect=[
            {"action": "wait", "seconds": 0.05},
            {"action": "done", "reason": "Completed bounded check"},
        ]):
            run = agent.run_task("Verify bounded plan-act-done loop", max_steps=4)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(len(run["steps"]), 2)
        self.assertTrue(run["steps"][0]["verified"])

    def test_computer_control_inspect_ui_and_action_discovery(self):
        from core.action_loader import discover_actions
        ar = discover_actions(_PAI_DIR / "actions", logger=lambda m: None)
        self.assertTrue(ar.has("computer_control"))
        sm = SecurityManager()
        sm.mode = "creator"
        out = computer_control({"action": "inspect_ui"}, security_manager=sm)
        self.assertIn("Active window:", out)


if __name__ == "__main__":
    unittest.main()
