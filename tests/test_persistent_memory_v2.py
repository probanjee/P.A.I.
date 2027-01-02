"""Phase 2 tests: Persistent Memory Consolidator, Postgres CognitiveMemoryFact, Privacy & Restart Recovery."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from cognitive_engine.cognition.cognition_service import PerpetualCognitionService
from cognitive_engine.cognition.models import CognitiveMemoryFact, ensure_cognitive_tables
from core.memory_consolidator import extract_facts_from_text, MemoryConsolidator
from memory import memory_manager as mm
from visual_engine.config import get_config
from visual_engine.db.session import session_scope


class TestPhase2PersistentMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_mem_v2_"))
        self.facts_p = self.tmp / "facts.json"
        self.guest_p = self.tmp / "guest.json"

    def test_extract_facts_and_cross_restart_cold_reload(self):
        ep_p = self.tmp / "episodes.json"
        wk_p = self.tmp / "working.json"
        em_p = self.tmp / "empathy.json"

        svc1 = PerpetualCognitionService(
            episodes_path=ep_p,
            working_path=wk_p,
            empathy_path=em_p,
            sync_postgres=False,
        )
        res = svc1.record_turn(
            "user",
            "I prefer dark Stark telemetry HUDs. Save contact Boss +919876543210. "
            "I am building an autonomous robotics drone.",
            security_mode="creator",
            user_label="Prosun",
        )
        facts = res.get("extracted_facts") or []
        self.assertGreaterEqual(len(facts), 3)

        # Simulate full application restart (fresh PerpetualCognitionService instance)
        del svc1
        svc2 = PerpetualCognitionService(
            episodes_path=ep_p,
            working_path=wk_p,
            empathy_path=em_p,
            sync_postgres=False,
        )
        rows = svc2.consolidator.list_facts(security_mode="creator")
        vals = " | ".join(f"{r['category']}:{r['value']}" for r in rows)
        self.assertIn("+919876543210", vals)
        self.assertIn("autonomous robotics drone", vals.lower())

        # Guest normal mode MUST NOT read Creator facts
        guest_rows = svc2.consolidator.list_facts(security_mode="normal")
        self.assertEqual(guest_rows, [])

    def test_normal_mode_isolation_and_pinning(self):
        cons = MemoryConsolidator(
            use_global_long_term=False,
            fallback_facts_path=self.facts_p,
            guest_facts_path=self.guest_p,
            sync_postgres=False,
        )
        cons.upsert_fact("projects", "secret_pai_v2", "Neural telephony bridge", security_mode="creator")
        cons.upsert_fact("notes", "guest_note", "Ask weather at 5 PM", security_mode="normal")

        c_vals = [r["key"] for r in cons.list_facts(security_mode="creator")]
        g_vals = [r["key"] for r in cons.list_facts(security_mode="normal")]
        self.assertIn("secret_pai_v2", c_vals)
        self.assertNotIn("guest_note", c_vals)
        self.assertIn("guest_note", g_vals)
        self.assertNotIn("secret_pai_v2", g_vals)

        msg = cons.pin_fact("secret_pai_v2", category="projects", pinned=True, security_mode="creator")
        self.assertIn("Pinned", msg)
        pinned_row = [r for r in cons.list_facts(security_mode="creator") if r["key"] == "secret_pai_v2"][0]
        self.assertTrue(pinned_row["pinned"])

    def test_pop_last_session_archives_without_deleting_history(self):
        temp_lt = self.tmp / "long_term.json"
        with patch.object(mm, "MEMORY_PATH", temp_lt):
            mm.save_session_summary("Finished Apex Phase 1 latency tuning.", "English")
            popped = mm.pop_last_session()
            self.assertIsNotNone(popped)
            self.assertIn("Apex Phase 1", popped["summary"])

            # Second pop returns None so morning briefing doesn't repeat itself
            self.assertIsNone(mm.pop_last_session())

            # Archive still holds the summary forever across restarts!
            archive = mm.get_session_archive(limit=5)
            self.assertEqual(len(archive), 1)
            self.assertIn("Apex Phase 1", archive[0]["summary"])

    def test_postgres_cognitive_memory_facts_persistence(self):
        ok = ensure_cognitive_tables()
        self.assertTrue(ok)
        test_key = f"pg_test_{uuid.uuid4().hex[:8]}"
        cons = MemoryConsolidator(
            use_global_long_term=False,
            fallback_facts_path=self.facts_p,
            guest_facts_path=self.guest_p,
            sync_postgres=True,
        )
        cons.upsert_fact("projects", test_key, "PostgreSQL persistence verified", security_mode="creator", pinned=True)

        url = get_config().postgres_url
        with session_scope(url) as db:
            row = db.execute(
                select(CognitiveMemoryFact).where(CognitiveMemoryFact.fact_key == test_key)
            ).scalar_one_or_none()
            self.assertIsNotNone(row)
            self.assertEqual(row.fact_value, "PostgreSQL persistence verified")
            self.assertTrue(row.pinned)
            db.delete(row)


if __name__ == "__main__":
    unittest.main()
