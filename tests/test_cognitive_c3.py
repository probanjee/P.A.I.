"""Phase C3 tests: Advanced Analysis & Tactical Logic (IsolationForest, routine ML, privacy)."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PAI_DIR = Path(__file__).resolve().parent.parent
if str(PAI_DIR) not in sys.path:
    sys.path.insert(0, str(PAI_DIR))

from actions.proactive import ProactiveEngine  # noqa: E402
from actions.tactical_advisor import TOOL as TAC_TOOL, tactical_advisor  # noqa: E402
from cognitive_engine.cognition.cognition_service import PerpetualCognitionService  # noqa: E402
from cognitive_engine.tactical import engine as tac_engine_mod  # noqa: E402
from cognitive_engine.tactical.engine import TacticalEngine, _sample_live_telemetry  # noqa: E402
from cognitive_engine.tactical.models import (  # noqa: E402
    TacticalBriefing,
    TacticalTelemetrySample,
    ensure_tactical_tables,
)
from core import autonomous_mind  # noqa: E402
from core.action_loader import discover_actions  # noqa: E402
from core.security import NORMAL_USER_TOOLS  # noqa: E402
from visual_engine.config import get_config  # noqa: E402
from visual_engine.db import session_scope  # noqa: E402


class _FakeSecurity:
    def __init__(self, mode: str = "creator"):
        self.mode = mode


class TestPhaseC3TacticalMLAndPrivacy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_c3_unit_"))
        self.eng = TacticalEngine(
            telemetry_path=self.tmp / "telemetry.json",
            routines_path=self.tmp / "routines.json",
            sync_postgres=False,
            min_baseline_samples=8,
            min_routine_obs=3,
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_action_discovery_and_creator_mutation_gates(self):
        self.assertIn("tactical_advisor", NORMAL_USER_TOOLS)
        self.assertEqual(TAC_TOOL["security_tier"], "normal")
        reg = discover_actions(PAI_DIR / "actions")
        self.assertTrue(reg.has("tactical_advisor"))

        locked_out = tactical_advisor({"action": "briefing"}, security_manager=_FakeSecurity("locked"))
        self.assertIn("locked", locked_out.lower())

        with patch.object(tac_engine_mod, "_ENGINE_SINGLETON", self.eng):
            # Normal user cannot mutate baselines/routines
            for mut_act in ("record_sample", "learn_routine", "reset_baseline"):
                res = tactical_advisor(
                    {"action": mut_act, "label": "test"},
                    security_manager=_FakeSecurity("normal"),
                )
                self.assertIn("Creator biometric verification", res)

            # Creator can mutate and inspect
            add_res = tactical_advisor(
                {"action": "record_sample", "cpu_percent": 20.0, "ram_percent": 40.0},
                security_manager=_FakeSecurity("creator"),
            )
            self.assertIn("INSUFFICIENT_BASELINE", add_res)

    def test_live_telemetry_probe_reads_real_hardware_snapshot(self):
        snap = _sample_live_telemetry()
        self.assertGreater(snap["ram_percent"], 0.0)
        self.assertGreater(snap["vram_used_mb"], 0.0)

    def test_isolation_forest_anomaly_and_drift_detection(self):
        # Cold start honesty
        cold = self.eng.anomaly.assess_latest()
        self.assertEqual(cold.status, "INSUFFICIENT_BASELINE")
        self.assertIsNone(cold.isolation_score)
        self.assertFalse(cold.is_anomaly)

        # Build 12 steady baseline samples
        for i in range(12):
            _, rep = self.eng.record_telemetry(
                {
                    "cpu_percent": 18.0 + (i % 4) * 1.5,
                    "ram_percent": 46.0 + (i % 3) * 0.8,
                    "gpu_percent": 10.0 + (i % 3) * 2.0,
                    "vram_used_mb": 980.0 + (i % 3) * 35.0,
                    "cpu_temp_c": 52.0 + (i % 3) * 0.7,
                    "iot_offline_count": 0,
                },
                persist_pg=False,
            )
        self.assertEqual(rep.status, "NOMINAL")
        self.assertFalse(rep.is_anomaly)
        self.assertIsNotNone(rep.isolation_score)

        # Inject gradual thermal + VRAM creep followed by sharp multi-metric spike
        for step in range(4):
            self.eng.record_telemetry(
                {
                    "cpu_percent": 26.0 + step * 5.0,
                    "ram_percent": 54.0 + step * 4.5,
                    "gpu_percent": 30.0 + step * 10.0,
                    "vram_used_mb": 1800.0 + step * 750.0,
                    "cpu_temp_c": 61.0 + step * 4.0,
                    "iot_offline_count": 0,
                },
                persist_pg=False,
            )

        _, spike_rep = self.eng.record_telemetry(
            {
                "cpu_percent": 94.0,
                "ram_percent": 95.0,
                "gpu_percent": 99.0,
                "vram_used_mb": 7850.0,
                "cpu_temp_c": 91.0,
                "iot_offline_count": 2,
            },
            persist_pg=False,
        )
        self.assertEqual(spike_rep.status, "ANOMALY")
        self.assertTrue(spike_rep.is_anomaly)
        self.assertTrue(len(spike_rep.drivers) >= 2)
        self.assertIn("IsolationForest", spike_rep.summary)

    def test_routine_predictor_and_biometric_privacy_isolation(self):
        cold = self.eng.predictor.predict_next(hour=9, weekday=1, security_mode="creator")
        self.assertEqual(cold["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(cold["predictions"], [])

        # Observe morning Creator habits + transition chain
        self.eng.predictor.observe_event("Morning GitHub triage", hour=9, weekday=1, security_mode="creator")
        self.eng.predictor.observe_event("Morning GitHub triage", hour=9, weekday=2, security_mode="creator")
        self.eng.predictor.observe_event("Morning GitHub triage", hour=9, weekday=3, security_mode="creator")
        self.eng.predictor.observe_event("Run CUDA thermal benchmark", hour=9, weekday=4, security_mode="creator")
        self.eng.predictor.observe_event("Export Blender GLB pack", hour=9, weekday=4, security_mode="creator")
        self.eng.predictor.observe_event("Night standby", hour=23, weekday=4, security_mode="creator")

        # Creator sees frequent morning habit at 09:00
        morning = self.eng.predictor.predict_next(hour=9, weekday=2, security_mode="creator", top_k=3)
        self.assertEqual(morning["status"], "READY")
        self.assertEqual(morning["predictions"][0]["label"], "Morning GitHub triage")
        self.assertGreater(morning["predictions"][0]["confidence"], 0.2)

        # Markov follow-up after "Run CUDA thermal benchmark" predicts "Export Blender GLB pack"
        chain = self.eng.predictor.predict_next(
            hour=9,
            weekday=4,
            last_label="Run CUDA thermal benchmark",
            security_mode="creator",
        )
        labels = [p["label"] for p in chain["predictions"]]
        self.assertIn("Export Blender GLB pack", labels)

        # Guest normal & locked must NOT see Creator private habits
        guest = self.eng.predictor.predict_next(hour=9, weekday=2, security_mode="normal")
        self.assertEqual(guest["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(guest["predictions"], [])

        locked = self.eng.predictor.predict_next(hour=9, weekday=2, security_mode="locked")
        self.assertEqual(locked["status"], "LOCKED")
        self.assertEqual(locked["predictions"], [])


class TestPhaseC3PostgresAndPromptIntegration(unittest.TestCase):
    def test_postgres_persistence_and_autonomous_mind_prompt_isolation(self):
        cfg = get_config()
        self.assertTrue(ensure_tactical_tables(cfg.postgres_url))

        tmp = Path(tempfile.mkdtemp(prefix="pai_c3_pg_"))
        cog = PerpetualCognitionService(
            episodes_path=tmp / "ep.json",
            working_path=tmp / "wc.json",
            empathy_path=tmp / "emp.json",
            sync_postgres=False,
        )
        cog.episodic.pin_goal("Ship Zero-Cost C3 tactical regression gates")

        eng = TacticalEngine(
            telemetry_path=tmp / "tele.json",
            routines_path=tmp / "rout.json",
            database_url=cfg.postgres_url,
            sync_postgres=True,
            min_baseline_samples=4,
            min_routine_obs=2,
            cognition_service=cog,
        )

        sample_ids: list[str] = []
        brief_ids: list[str] = []
        try:
            for i in range(5):
                entry, _ = eng.record_telemetry(
                    {
                        "cpu_percent": 22.0 + i,
                        "ram_percent": 45.0,
                        "gpu_percent": 15.0,
                        "vram_used_mb": 1024.0,
                        "cpu_temp_c": 54.0,
                        "iot_offline_count": 0,
                    },
                    persist_pg=True,
                )
                sample_ids.append(entry["id"])

            eng.predictor.observe_event("Inspect RTX 5050 VRAM", hour=14, weekday=3, security_mode="creator")
            eng.predictor.observe_event("Inspect RTX 5050 VRAM", hour=14, weekday=4, security_mode="creator")

            brief = eng.generate_briefing(security_mode="creator", hour=14, weekday=3, persist_pg=True)
            brief_ids.append(brief["id"])

            with session_scope(cfg.postgres_url) as db:
                self.assertIsNotNone(db.get(TacticalTelemetrySample, sample_ids[-1]))
                row_b = db.get(TacticalBriefing, brief_ids[0])
                self.assertIsNotNone(row_b)
                self.assertIn("Ship Zero-Cost C3 tactical regression gates", row_b.summary)

            with patch.object(tac_engine_mod, "_ENGINE_SINGLETON", eng):
                creator_ctx = autonomous_mind.prompt_context(security_mode="creator")
                self.assertIn("[TACTICAL INTELLIGENCE BRIEFING", creator_ctx)
                self.assertIn("Ship Zero-Cost C3 tactical regression gates", creator_ctx)
                self.assertIn("Inspect RTX 5050 VRAM", creator_ctx)

                normal_ctx = autonomous_mind.prompt_context(security_mode="normal")
                self.assertNotIn("Ship Zero-Cost C3 tactical regression gates", normal_ctx)
                self.assertNotIn("Inspect RTX 5050 VRAM", normal_ctx)

            pro = ProactiveEngine()
            prompt = pro.build_prompt(memory={}, tactical_context=creator_ctx)
            self.assertIn("[TACTICAL INTELLIGENCE BRIEFING", prompt)
        finally:
            with session_scope(cfg.postgres_url) as db:
                for sid in sample_ids:
                    r = db.get(TacticalTelemetrySample, sid)
                    if r is not None:
                        db.delete(r)
                for bid in brief_ids:
                    b = db.get(TacticalBriefing, bid)
                    if b is not None:
                        db.delete(b)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
