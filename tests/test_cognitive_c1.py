"""Phase C1 verification: Perpetual Cognition, TF-IDF Episodic Recall, Empathy & Reconnect Continuity."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.cognition_control import cognition_control
from actions.proactive import ProactiveEngine
from cognitive_engine.cognition import EmpathyTracker, EpisodicMemoryStore, PerpetualCognitionService
from cognitive_engine.cognition.models import CognitiveEpisode, ensure_cognitive_tables
from core.action_loader import discover_actions
from core.emotion import EmotionEngine
from core.security import SecurityManager
from visual_engine.config import get_config
from visual_engine.db.session import session_scope


class TestPhaseC1EpisodicAndEmpathy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_c1_"))
        self.svc = PerpetualCognitionService(
            episodes_path=self.tmp / "episodes.json",
            working_path=self.tmp / "working_context.json",
            empathy_path=self.tmp / "empathy_state.json",
            sync_postgres=False,
        )

    def test_tfidf_semantic_recall_goal_tracking_and_privacy_isolation(self):
        self.svc.record_turn(
            "user",
            "We need to finish the MQTT lighting hub and calibrate the ESP32 kitchen sensor.",
            security_mode="creator",
            user_label="Prosun",
        )
        self.svc.record_turn(
            "assistant",
            "Noted. I will track the ESP32 kitchen MQTT sensor calibration goal.",
            security_mode="creator",
        )
        self.svc.record_turn(
            "user",
            "Public weather check: what is the forecast for Kolkata today?",
            security_mode="normal",
            user_label="Guest",
        )

        # Creator query matches semantically even with different phrasing
        creator_hits = self.svc.episodic.search("smart sensor calibration for home lights", security_mode="creator")
        self.assertGreater(len(creator_hits), 0)
        self.assertIn("ESP32", creator_hits[0]["text"])

        # Normal user MUST NOT see private Creator episodes or active goals
        normal_hits = self.svc.episodic.search("ESP32 kitchen sensor", security_mode="normal")
        self.assertEqual(normal_hits, [])
        normal_ctx = self.svc.build_prompt_context(security_mode="normal")
        self.assertNotIn("ESP32", normal_ctx)

        # Creator context preserves auto-extracted goal across cold restarts!
        restarted = PerpetualCognitionService(
            episodes_path=self.tmp / "episodes.json",
            working_path=self.tmp / "working_context.json",
            empathy_path=self.tmp / "empathy_state.json",
            sync_postgres=False,
        )
        ctx = restarted.build_prompt_context(security_mode="creator")
        self.assertIn("Active ongoing goals:", ctx)
        self.assertIn("ESP32 kitchen sensor", ctx)

        restarted.episodic.complete_goal("ESP32 kitchen sensor")
        self.assertEqual(restarted.episodic.get_working_state(security_mode="creator")["active_goals"], [])

    def test_empathy_smoothing_proactive_modulation_and_emotion_engine(self):
        emp = EmpathyTracker(state_path=self.tmp / "emp.json", alpha=0.5)
        st1 = emp.observe_user_text("I am exhausted and overwhelmed — the deadline build is still failing!", local_hour=2)
        self.assertLess(st1.valence, 0.0)
        self.assertGreater(st1.stress_load, 0.45)
        self.assertIn(st1.support_style, ("calm_supportive", "gentle_deescalation"))
        self.assertGreater(st1.proactive_cooldown_mult, 1.2)

        # ProactiveEngine stretches cooldown under user stress & injects empathy posture
        pe = ProactiveEngine(min_silence_secs=0, check_cooldown=60)
        pe.mark_triggered()
        self.assertFalse(pe.should_trigger(time.monotonic(), cooldown_multiplier=st1.proactive_cooldown_mult))
        prompt = pe.build_prompt({}, empathy_context=emp.prompt_guidance())
        self.assertIn("Empathy Posture:", prompt)

        # Positive turns smoothly recover mood over turns (never harsh flip on noise)
        st2 = emp.observe_user_text("Awesome, fixed it! Thank you so much, everything passed!", local_hour=14)
        st3 = emp.observe_user_text("Brilliant, great job — let's explore next steps!", local_hour=14)
        self.assertGreater(st3.valence, st1.valence)

        ee = EmotionEngine()
        ee.set("focused", 0.9, reason="deep_work")
        e, i, _ = ee.smooth_shift("happy", 0.40, reason="small_nudge")
        self.assertEqual(e, "focused")  # low-intensity flip resisted
        e2, i2, _ = ee.smooth_shift("happy", 0.85, reason="clear_celebration")
        self.assertEqual(e2, "happy")

    def test_cognition_action_discovery_and_security_gates(self):
        reg = discover_actions(_PAI_DIR / "actions")
        self.assertTrue(reg.has("cognition_control"))

        sec = SecurityManager()
        sec.mode = "locked"
        locked_out = cognition_control({"action": "status"}, security_manager=sec)
        self.assertIn("Access locked", locked_out)

        sec.mode = "normal"
        denied_pin = cognition_control({"action": "pin_goal", "goal": "secret"}, security_manager=sec)
        self.assertIn("Creator", denied_pin)


class TestPhaseC1PostgresAndMainContinuity(unittest.TestCase):
    def test_postgres_episode_persistence_and_main_reconnect_continuity(self):
        cfg = get_config()
        self.assertTrue(ensure_cognitive_tables(cfg.postgres_url))

        tmp = Path(tempfile.mkdtemp(prefix="pai_c1_pg_"))
        svc = PerpetualCognitionService(
            episodes_path=tmp / "episodes.json",
            working_path=tmp / "working_context.json",
            empathy_path=tmp / "empathy_state.json",
            database_url=cfg.postgres_url,
            sync_postgres=True,
        )
        tag = f"pg-c1-{uuid.uuid4().hex[:8]}"
        res = svc.record_turn(
            "user",
            f"Verify PostgreSQL continuity tag {tag} for perpetual cognition.",
            security_mode="creator",
            user_label="Prosun",
            session_id=tag,
        )
        ep_id = res["episode"]["id"]
        try:
            with session_scope(cfg.postgres_url) as db:
                row = db.get(CognitiveEpisode, ep_id)
                self.assertIsNotNone(row)
                self.assertIn(tag, row.text)
                self.assertEqual(row.session_id, tag)

            # Verify PaiLive._build_config injects cognition context into system prompt across reconnect
            import main

            class _FakeUI:
                muted = False
                def set_emotion(self, *a, **kw): pass
                def write_log(self, *a, **kw): pass
                def set_state(self, *a, **kw): pass
                def __getattr__(self, _n): return lambda *a, **kw: None

            with patch("core.biometrics.has_any_profile", return_value=False):
                pai = main.PaiLive(_FakeUI())
            pai._security.mode = "creator"
            pai._cognition = svc
            live_cfg = pai._build_config()
            raw_si = getattr(live_cfg, "system_instruction", None)
            if isinstance(raw_si, str):
                sys_inst = raw_si
            elif hasattr(raw_si, "parts"):
                sys_inst = "\n".join(getattr(p, "text", "") or "" for p in (raw_si.parts or []))
            else:
                sys_inst = str(raw_si or "")
            self.assertIn("[PERPETUAL COGNITION & EMPATHY CONTEXT]", sys_inst)
            self.assertIn(tag, sys_inst)

            offline_prompt = pai._build_offline_system_prompt()
            self.assertIn("[PERPETUAL COGNITION & EMPATHY CONTEXT]", offline_prompt)
            self.assertIn(tag, offline_prompt)
        finally:
            import shutil
            from cognitive_engine.cognition.models import CognitiveWorkingState
            with session_scope(cfg.postgres_url) as db:
                row = db.get(CognitiveEpisode, ep_id)
                if row is not None:
                    db.delete(row)
                ws = db.get(CognitiveWorkingState, "primary")
                if ws is not None and (
                    tag in repr(ws.recent_topics_json or [])
                    or tag in repr(ws.active_goals_json or [])
                    or (ws.turn_count == 1 and ws.user_label == "Prosun")
                ):
                    db.delete(ws)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
