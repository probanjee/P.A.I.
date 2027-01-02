"""Phase 3 tests: Zero-cost Android ADB + Bluetooth HFP Telephony, Gmail Shortlist Parser & Multilingual FSM."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.phone_call import TOOL, phone_call
from cognitive_engine.cognition.models import CallTranscriptRecord, ensure_cognitive_tables
from core.security import SecurityManager
from core.telephony.android_hfp_bridge import (
    CallTransport,
    find_adb_exe,
    preflight_hardware_check,
    sanitize_phone_number,
)
from core.telephony.call_session import MultilingualCallEngine, build_opening_script
from core.telephony.mail_alert_watcher import extract_interview_alert
from visual_engine.config import get_config
from visual_engine.db.session import session_scope


class _LoopbackTestTransport(CallTransport):
    name = "loopback_test"

    def __init__(self, responses: list[bytes]):
        self.responses = list(responses)
        self.spoken: list[tuple[str, str]] = []
        self.dialed = ""
        self.hung_up = False

    def dial(self, phone_number: str) -> tuple[bool, str]:
        self.dialed = phone_number
        return True, "Dialed in test"

    def wait_for_answer(self, timeout_s: float = 25.0) -> tuple[bool, str]:
        return True, "Answered"

    def speak(self, text: str, language: str = "English") -> None:
        self.spoken.append((language, text))

    def listen(self, timeout_s: float = 9.0) -> tuple[bytes, int]:
        if self.responses:
            return self.responses.pop(0), 16000
        return b"", 16000

    def hangup(self) -> None:
        self.hung_up = True


class TestPhase3Telephony(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_call_v2_"))

    def test_adb_installed_and_honest_preflight_when_phone_disconnected(self):
        adb = find_adb_exe()
        self.assertIsNotNone(adb)
        self.assertTrue(Path(adb).is_file())
        self.assertEqual(sanitize_phone_number("+91 98765-43210"), "+919876543210")
        self.assertEqual(sanitize_phone_number("abc-invalid"), "")

        chk = preflight_hardware_check()
        self.assertIn("ready", chk)
        self.assertIn("missing", chk)
        # No phone paired on test host -> must NOT claim ready=True falsely
        if not chk["authorized_devices"]:
            self.assertFalse(chk["ready"])

    def test_opening_scripts_and_gmail_shortlist_parser(self):
        s1 = build_opening_script("boss_checkin")
        self.assertEqual(s1, "Hello, boss. Are you busy?")

        s2 = build_opening_script("project_update", project_update="Phase 3 telephony ready")
        self.assertIn("small update about your project", s2)

        parsed = extract_interview_alert(
            sender="careers@nvidia.com",
            subject="Interview Invitation from Nvidia",
            body="Congratulations! You have been shortlisted for the role of Robotics AI Engineer.",
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["company_name"], "Nvidia")
        self.assertIn("Robotics AI Engineer", parsed["job_role"])
        self.assertIn("shortlisted you", parsed["call_script"])

        s4 = build_opening_script(
            "third_party_relay",
            contact_name="Rohit",
            assistant_label="PAI",
            owner_name="Prosun",
            user_message="Please join the 5 PM sync.",
        )
        self.assertIn("Hello Rohit. I'm PAI, Prosun's assistant", s4)

    def test_multilingual_call_opens_english_then_adapts_and_persists_pg(self):
        self.assertTrue(ensure_cognitive_tables())
        tr = _LoopbackTestTransport(responses=[b"RIFF_FAKE_WAV_HI", b""])
        eng = MultilingualCallEngine(tr, log_path=self.tmp / "call_logs.json", sync_postgres=True)

        with patch.object(eng, "transcribe_and_detect_language", return_value=("Haan bolo, kya update hai?", "Hindi")), \
             patch.object(eng, "generate_callee_reply", return_value="Sir, Phase 3 complete ho gaya hai."):
            res = eng.run_call(
                phone_number="+919876543210",
                contact_name="Boss",
                scenario="boss_checkin",
                max_turns=2,
            )

        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["initial_language"], "English")
        self.assertEqual(res["detected_language"], "Hindi")
        # Turn 1 must be English, Turn 2 adapts to Hindi
        self.assertEqual(tr.spoken[0][0], "English")
        self.assertEqual(tr.spoken[0][1], "Hello, boss. Are you busy?")
        self.assertEqual(tr.spoken[1][0], "Hindi")
        self.assertTrue(tr.hung_up)

        with session_scope(get_config().postgres_url) as db:
            row = db.get(CallTranscriptRecord, res["id"])
            self.assertIsNotNone(row)
            self.assertEqual(row.detected_language, "Hindi")
            db.delete(row)

    def test_creator_security_gate_and_confirmation_required(self):
        self.assertEqual(TOOL["security_tier"], "creator")
        sm = SecurityManager()
        sm.mode = "normal"
        ok, _ = sm.is_tool_allowed("phone_call")
        self.assertFalse(ok)

        sm.mode = "creator"
        with patch("core.confirm.request_draft", return_value={"approved": False, "text": ""}):
            out = phone_call(
                {"action": "place_call", "phone_number": "+919876543210", "scenario": "boss_checkin"},
                security_manager=sm,
            )
        self.assertIn("CONFIRMATION_CANCELLED", out)


if __name__ == "__main__":
    unittest.main()
