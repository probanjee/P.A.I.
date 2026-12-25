"""Tests for Creator-Exclusive Naming, Frustrated Emotion, and Cold Shutdown Guard."""
from __future__ import annotations

from pathlib import Path
import sys
import time
import unittest

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core import emotion as _emo
from core import name_guard as ng
from core.security import SecurityManager


class TestNameGuardAndFrustration(unittest.TestCase):
    def setUp(self):
        ng.reset_guard_for_tests()

    def tearDown(self):
        ng.reset_guard_for_tests()

    def test_frustrated_emotion_supported(self):
        self.assertIn("frustrated", _emo.EMOTIONS)
        b, l, w, s, sm, rl = _emo.face_params("frustrated", 1.0)
        self.assertLess(b, 0)   # furrowed brows
        self.assertLess(sm, 0)  # scowl curve
        _, _, _, rgb, mix = _emo.orb_emotion_params("frustrated", 1.0)
        self.assertGreater(rgb[0], 200)
        self.assertGreater(mix, 0.5)
        inf_emo, _ = _emo.infer_emotion_from_text("I cannot tolerate such disrespectful behavior.")
        self.assertEqual(inf_emo, "frustrated")

    def test_creator_exempt_non_creator_caught_without_false_positives(self):
        creator_sec = {"mode": "creator", "face_role": "creator", "voice_mismatch": False, "user_label": "Prosun Banerjee"}
        normal_sec = {"mode": "normal", "face_role": "normal", "voice_mismatch": False, "user_label": "Rahul"}
        mismatch_sec = {"mode": "voice_mismatch", "face_role": "creator", "voice_mismatch": True, "user_label": "Speaker"}

        # Creator Prosun Banerjee is exempt from triggers
        for phrase in ("Hey Jarvis", "Hey Friday, status report", "Hey PAI open chrome"):
            self.assertIsNone(ng.check_violation(phrase, creator_sec))

        # Non-Creator wrong names trigger cleanly with user's exact name
        for phrase, exp_called, exp_pai in (
            ("Hey Jarvis, open notepad", "Jarvis", False),
            ("Listen Friday, tell me the news", "Friday", False),
            ("Hey Alexa play songs", "Alexa", False),
            ("Hey PAI check my files", "PAI", True),
            ("Your name is ChatGPT", "ChatGPT", False),
        ):
            v = ng.check_violation(phrase, normal_sec)
            self.assertIsNotNone(v, f"Expected violation for: {phrase}")
            self.assertEqual(v.called_name, exp_called)
            self.assertEqual(v.is_pai_misuse, exp_pai)
            self.assertEqual(v.user_name, "Rahul")

        # Voice mismatch (imposter speaking after Creator face) also caught
        v_mm = ng.check_violation("Jarvis, run dev mode", mismatch_sec)
        self.assertIsNotNone(v_mm)
        self.assertEqual(v_mm.called_name, "Jarvis")

        # Innocent weekday / English words must NEVER trigger shutdown
        for safe_phrase in (
            "Hey Prosenjit, what's the weather on Friday?",
            "Schedule my dentist appointment for Friday's afternoon",
            "Paint the button blue please",
            "Thanks Prosenjit, check pairs of numbers",
        ):
            self.assertIsNone(ng.check_violation(safe_phrase, normal_sec), f"False positive on: {safe_phrase}")

    def test_cold_slang_reprimand_order_and_mocked_shutdown(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            lock_p = Path(td) / "lockout.json"
            normal_sec = {"mode": "normal", "face_role": "normal", "voice_mismatch": False, "user_label": "Rohan"}
            v = ng.check_violation("Hey Jarvis, what time is it?", normal_sec)
            self.assertIsNotNone(v)

            events: list[tuple] = []
            reply = ng.execute_violation_protocol(
                v,
                asst_name="Prosenjit",
                on_emotion=lambda em, it, rsn: events.append(("emotion", em, it)),
                on_log=lambda m: events.append(("log", m)),
                on_interrupt=lambda: events.append(("interrupt",)),
                on_speak=lambda txt: events.append(("speak", txt)),
                save_summary_fn=lambda: events.append(("save",)),
                shutdown_os_fn=lambda: events.append(("shutdown_os",)),
                exit_app_fn=lambda: events.append(("exit_app",)),
                tail_pause_s=0.01,
                lockout_path=lock_p,
            )
            self.assertIsNotNone(reply)
            self.assertIn("Rohan", reply)
            self.assertIn("Jarvis", reply)
            self.assertIn("cannot tolerate", reply.lower())

            for _ in range(40):
                if any(ev[0] == "exit_app" for ev in events):
                    break
                time.sleep(0.02)

            kinds = [ev[0] for ev in events]
            self.assertIn("emotion", kinds)
            self.assertIn("speak", kinds)
            self.assertIn("shutdown_os", kinds)
            self.assertIn("exit_app", kinds)
            self.assertLess(kinds.index("speak"), kinds.index("shutdown_os"))
            emo_ev = [ev for ev in events if ev[0] == "emotion"][0]
            self.assertEqual(emo_ev[1], "frustrated")
            self.assertEqual(emo_ev[2], 1.0)

            active_lock = ng.get_active_lockout(lock_p)
            self.assertIsNotNone(active_lock)
            self.assertEqual(active_lock["user_name"], "Rohan")
            warn = ng.build_reopen_lockout_warning(active_lock)
            self.assertIn("Rohan", warn)
            self.assertIn("Prosun Banerjee", warn)

    def test_disrespect_slang_and_reopen_lockout_blocks_normal_until_creator(self):
        import tempfile
        from unittest.mock import patch

        normal_sec = {"mode": "normal", "face_role": "normal", "voice_mismatch": False, "user_label": "Sam"}
        v_slang = ng.check_violation("Shut up stupid bot", normal_sec)
        self.assertIsNotNone(v_slang)
        self.assertEqual(v_slang.kind, "disrespect_slang")
        rep = ng.build_cold_reprimand("Sam", "", kind="disrespect_slang")
        self.assertIn("Sam", rep)
        self.assertIn("cannot tolerate", rep.lower())
        self.assertIn("shutting down the whole system", rep.lower())

        with tempfile.TemporaryDirectory() as td:
            lock_p = Path(td) / "lockout.json"
            with patch.object(ng, "LOCKOUT_PATH", lock_p), \
                 patch("core.biometrics.has_any_profile", return_value=True), \
                 patch("core.biometrics.has_creator_voice", return_value=True):
                ng.record_lockout("Sam", "disrespect_slang", kind="disrespect_slang", path=lock_p)
                sm = SecurityManager()
                # Normal user cannot bypass lockout on reopen
                m_norm = sm.apply_face_result(True, "normal", "Sam", 0.92, True)
                self.assertEqual(m_norm, "locked")
                self.assertIsNotNone(ng.get_active_lockout(lock_p))

                # Wake downgrade to Normal stays locked while lockout is active
                m_wake, _ = sm.apply_wake_tier("normal")
                self.assertEqual(m_wake, "locked")

                # Creator face + voice unlocks and clears lockout
                m_cr_face = sm.apply_face_result(True, "creator", "Prosun", 0.95, True)
                self.assertEqual(m_cr_face, "creator_pending_voice")
                m_cr_voice, _ = sm.apply_voice_result(True, 0.91, 0)
                self.assertEqual(m_cr_voice, "creator")
                self.assertIsNone(ng.get_active_lockout(lock_p))

    def test_prompt_and_security_context_include_name_guard_rule(self):
        prompt_txt = (_PAI_DIR / "core" / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn("cannot tolerate such behavior", prompt_txt)
        sm = SecurityManager()
        sm.mode = "normal"
        sm.user_label = "Ananya"
        ctx = sm.prompt_context()
        self.assertIn("[NAME GUARD]", ctx)
        self.assertIn("Ananya", ctx)


if __name__ == "__main__":
    unittest.main()
