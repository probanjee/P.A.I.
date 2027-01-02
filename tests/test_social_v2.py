"""Phase 5 tests: Social Media Engine, Postgres Persistence, CSV Analytics & Gated Publishing."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.social_manager import TOOL, social_manager
from cognitive_engine.social.engine import SocialMediaEngine
from cognitive_engine.social.models import SocialCampaign, SocialMetricRecord, SocialPost, ensure_social_tables
from core.security import SecurityManager
from visual_engine.config import get_config
from visual_engine.db.session import session_scope


class TestPhase5SocialMedia(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_social_v2_"))
        self.state_p = self.tmp / "social_state.json"

    def test_campaign_planning_and_postgres_persistence(self):
        self.assertTrue(ensure_social_tables())
        eng = SocialMediaEngine(state_path=self.state_p, sync_postgres=True)
        res = eng.plan_campaign(
            "PAI v2 Launch",
            goal="Showcase local dual-GPU AI and holographic ops",
            platforms=["instagram", "linkedin", "x", "youtube"],
            use_ai=False,
        )
        camp = res["campaign"]
        posts = res["posts"]
        self.assertEqual(len(posts), 4)
        plats = {p["platform"] for p in posts}
        self.assertEqual(plats, {"instagram", "linkedin", "x", "youtube"})

        url = get_config().postgres_url
        with session_scope(url) as db:
            crow = db.get(SocialCampaign, camp["id"])
            self.assertIsNotNone(crow)
            db.delete(crow)
            for p in posts:
                prow = db.get(SocialPost, p["id"])
                self.assertIsNotNone(prow)
                db.delete(prow)

    def test_gated_publish_and_honest_composer_fallback(self):
        eng = SocialMediaEngine(state_path=self.state_p, sync_postgres=False)
        post = eng.schedule_post(platform="linkedin", caption="Shipping Phase 5!", scheduled_for="2027-02-01T10:00:00")

        # Denied at confirm gate -> held as pending_approval
        with patch("core.confirm.request_draft", return_value={"approved": False, "text": ""}):
            out_cancel = eng.publish_post(post["id"])
        self.assertFalse(out_cancel["ok"])
        self.assertEqual(out_cancel["status"], "confirmation_cancelled")

        # Approved with no LinkedIn API key -> opens composer honestly (does NOT claim published)
        with patch("core.confirm.request_draft", return_value={"approved": True, "text": "Shipping Phase 5!"}), \
             patch("memory.config_manager.load_api_keys", return_value={}), \
             patch("actions.browser_control.browser_control", return_value="Opened"):
            out_ok = eng.publish_post(post["id"])
        self.assertTrue(out_ok["ok"])
        self.assertEqual(out_ok["status"], "composer_ready")

    def test_csv_metrics_import_and_empty_honesty(self):
        eng = SocialMediaEngine(state_path=self.state_p, sync_postgres=False)
        empty = eng.performance_summary()
        self.assertFalse(empty["has_data"])

        csv_p = self.tmp / "social_export.csv"
        csv_p.write_text(
            "platform,impressions,likes,comments,shares,clicks\n"
            "linkedin,1000,80,10,10,50\n"
            "youtube,2000,150,20,30,80\n",
            encoding="utf-8",
        )
        imp = eng.import_metrics_csv(str(csv_p))
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["imported"], 2)

        perf = eng.performance_summary()
        self.assertTrue(perf["has_data"])
        self.assertEqual(perf["impressions"], 3000)
        self.assertEqual(perf["engagements"], 300)
        self.assertEqual(perf["best_platform"], "youtube")
        self.assertAlmostEqual(perf["engagement_rate_pct"], 10.0, places=2)

    def test_security_tier_and_action_discovery(self):
        self.assertEqual(TOOL["security_tier"], "creator")
        sm = SecurityManager()
        sm.mode = "normal"
        self.assertIn("Access denied", social_manager({"action": "list_posts"}, security_manager=sm))

        from core.action_loader import discover_actions
        ar = discover_actions(_PAI_DIR / "actions", logger=lambda m: None)
        self.assertTrue(ar.has("social_manager"))


if __name__ == "__main__":
    unittest.main()
