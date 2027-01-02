"""Phase 1 tests: Latency Optimization Core, FastRouter, Ollama Streaming, Gemini Fast Ladder."""
from __future__ import annotations

import json
from pathlib import Path
import time
import unittest
from unittest.mock import MagicMock, patch

import sys
_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))


class TestPhase1LatencyCore(unittest.TestCase):

    def test_aggressive_config_defaults(self):
        from memory import config_manager as cm
        with patch.object(cm, "load_api_keys", return_value={}):
            self.assertTrue(cm.get_aggressive_latency_mode())
            self.assertFalse(cm.get_thinking_enabled())
            self.assertFalse(cm.get_proactive_audio_enabled())
            tt = cm.get_turn_tuning()
            self.assertTrue(tt["enabled"])
            self.assertLessEqual(tt["silence_ms"], 350)
            self.assertEqual(tt["end_sensitivity"], "high")

    def test_fast_router_matches_safe_local_commands_only(self):
        from core.fast_router import match_fast_command, try_fast_route

        self.assertEqual(match_fast_command("mute"), ("computer_settings", {"action": "mute"}, "Muted."))
        self.assertEqual(match_fast_command("set volume to 45%"), ("computer_settings", {"action": "set_volume", "value": 45}, "Volume set to 45%."))
        self.assertEqual(match_fast_command("open notepad"), ("open_app", {"app_name": "notepad"}, "Opening notepad."))

        # Never swallow conversational questions or multi-step chains or shutdown
        self.assertIsNone(match_fast_command("what is the time in Tokyo?"))
        self.assertIsNone(match_fast_command("open notepad and then write a poem"))
        self.assertIsNone(match_fast_command("shutdown the computer"))

        reg = MagicMock()
        reg.has.return_value = True
        reg.run.return_value = "Volume set to 45%."
        from core.security import SecurityManager
        sec = SecurityManager()
        sec.mode = "creator"

        t0 = time.perf_counter()
        handled, res, ack = try_fast_route("set volume to 45", reg, security_manager=sec)
        ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(handled)
        self.assertLess(ms, 50.0)
        reg.run.assert_called_once()

        # Respect real SecurityManager denial for normal user on creator-only tool
        sec.mode = "normal"
        handled2, _, _ = try_fast_route("set volume to 45", reg, security_manager=sec)
        self.assertFalse(handled2)

    def test_gemini_ladder_removes_dead_404_and_fixes_live_turn(self):
        from core import gemini
        self.assertNotIn("gemini-2.5-flash-lite", gemini._LADDERS[gemini.FAST])
        self.assertNotIn("gemini-2.0-flash", gemini._LADDERS[gemini.FAST])
        self.assertEqual(gemini._LADDERS[gemini.FAST][0], "gemini-3.1-flash-lite")

        src = (_PAI_DIR / "core" / "gemini.py").read_text(encoding="utf-8")
        self.assertIn("turn_complete", src)
        self.assertNotIn("timeout=1.5", src)

    def test_ollama_stream_sentence_chunking(self):
        from core.ollama_offline import OllamaOfflineEngine

        fake_ui = MagicMock()
        eng = OllamaOfflineEngine(
            ui=fake_ui,
            is_awake_fn=lambda: True,
            is_wake_enabled_fn=lambda: False,
            wake_feed_fn=lambda d: None,
            system_prompt_fn=lambda: "You are PAI.",
            input_device_idx_fn=lambda: None,
            output_device_idx_fn=lambda: None,
        )
        eng._model = "llama3:latest"

        lines = [
            json.dumps({"message": {"content": "Hello "}}).encode(),
            json.dumps({"message": {"content": "boss. "}}).encode(),
            json.dumps({"message": {"content": "Systems "}}).encode(),
            json.dumps({"message": {"content": "are ready!"}}).encode(),
        ]
        mock_resp = MagicMock()
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False
        mock_resp.raise_for_status.return_value = None
        mock_resp.iter_lines.return_value = lines

        spoken_chunks: list[str] = []
        with patch("core.ollama_offline._HTTP_SESSION.post", return_value=mock_resp):
            out = eng.chat("Status?", stream_speak_fn=spoken_chunks.append)

        self.assertEqual(out, "Hello boss. Systems are ready!")
        self.assertEqual(spoken_chunks, ["Hello boss.", "Systems are ready!"])

    def test_latency_tracker_snapshot(self):
        from core.latency_tracker import LatencyTracker
        tr = LatencyTracker()
        tr.record("side_call_ms", 1050.0)
        snap = tr.snapshot()
        self.assertIn("side_call_ms", snap)
        self.assertGreater(snap["side_call_ms"]["reduction_pct"], 75.0)

    def test_english_default_language_policy(self):
        from memory import config_manager as cm
        with patch.object(cm, "load_api_keys", return_value={}):
            self.assertEqual(cm.get_default_language(), "English")
        prompt_txt = (_PAI_DIR / "core" / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Default language is English.", prompt_txt)
        self.assertIn("cannot tolerate such behavior", prompt_txt)


if __name__ == "__main__":
    unittest.main()
