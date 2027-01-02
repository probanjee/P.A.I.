"""Phase 6 tests: Sales Intelligence Engine, CSV/XLSX/JSON/Gmail ingestion & IsolationForest anomalies."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.sales_tracker import TOOL, sales_tracker
from cognitive_engine.sales.engine import SalesIntelligenceEngine, extract_order_from_email
from cognitive_engine.sales.models import SalesInsight, SalesRecord, ensure_sales_tables
from core.security import SecurityManager
from visual_engine.config import get_config
from visual_engine.db.session import session_scope


class TestPhase6SalesIntelligence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_sales_v2_"))
        self.state_p = self.tmp / "sales_state.json"

    def test_empty_ledger_honesty_and_gmail_receipt_parser(self):
        eng = SalesIntelligenceEngine(state_path=self.state_p, sync_postgres=False)
        empty = eng.generate_insights(persist=False)
        self.assertFalse(empty["has_data"])
        self.assertEqual(empty["total_revenue"], 0.0)

        parsed = extract_order_from_email(
            sender="billing@stripe.com",
            subject="Payment received: Pro Plan Invoice #1042",
            body="Customer paid USD 149.50 successfully.",
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["currency"], "USD")
        self.assertAlmostEqual(parsed["amount"], 149.50, places=2)

    def test_csv_ingest_anomaly_detection_and_postgres_sync(self):
        self.assertTrue(ensure_sales_tables())
        eng = SalesIntelligenceEngine(state_path=self.state_p, sync_postgres=True)

        csv_p = self.tmp / "sales.csv"
        csv_p.write_text(
            "date,customer,product,channel,currency,amount,stage\n"
            "2027-01-01,Alice,PAI Core,linkedin,USD,100.0,won\n"
            "2027-01-02,Bob,PAI Core,instagram,USD,105.0,won\n"
            "2027-01-03,Cara,PAI Pro,linkedin,USD,110.0,won\n"
            "2027-01-04,Dan,PAI Core,direct,USD,115.0,won\n"
            "2027-01-05,Eve,PAI Pro,linkedin,USD,120.0,won\n"
            "2027-01-06,Frank,PAI Enterprise,linkedin,USD,1850.0,won\n"
            "2027-01-07,Grace,PAI Pro,x,USD,130.0,qualified\n",
            encoding="utf-8",
        )
        imp = eng.ingest_file(str(csv_p))
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["imported"], 7)

        out = eng.generate_insights(persist=True)
        self.assertTrue(out["has_data"])
        self.assertEqual(out["deal_count"], 6)
        self.assertAlmostEqual(out["total_revenue"], 2400.0, places=2)
        self.assertEqual(out["top_channel"], "linkedin")
        self.assertGreater(len(out["anomalies"]), 0)
        self.assertEqual(out["anomalies"][0]["date"], "2027-01-06")

        # Cleanup DB rows created in test
        recs = eng._load()["records"]
        ins = out["insights"]
        url = get_config().postgres_url
        with session_scope(url) as db:
            for r in recs:
                row = db.get(SalesRecord, r["id"])
                self.assertIsNotNone(row)
                db.delete(row)
            for i in ins:
                irow = db.get(SalesInsight, i["id"])
                if irow is not None:
                    db.delete(irow)

    def test_security_tier_and_action_discovery(self):
        self.assertEqual(TOOL["security_tier"], "creator")
        sm = SecurityManager()
        sm.mode = "normal"
        self.assertIn("Access denied", sales_tracker({"action": "insights"}, security_manager=sm))

        from core.action_loader import discover_actions
        ar = discover_actions(_PAI_DIR / "actions", logger=lambda m: None)
        self.assertTrue(ar.has("sales_tracker"))


if __name__ == "__main__":
    unittest.main()
