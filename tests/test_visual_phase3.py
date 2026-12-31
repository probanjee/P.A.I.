"""Futuristic Update (Phase 3) verification: Qwen2.5-VL 3B, SAM 2.1 small & worker routing."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core.security import SecurityManager
from dashboard.server import DashboardServer
from visual_engine.config import VISUAL_ENGINE_RELEASE, ZERO_COST_MODE, get_config
from visual_engine.db.models import VisualAsset, VisualAssetRelation, VisualJob, VisualModelRegistry, VisualNode
from visual_engine.db.session import session_scope
from visual_engine.permissions import VISUAL_ANALYZE, VISUAL_SEGMENT
from visual_engine.providers.sam2 import SAM2SegmentProvider
from visual_engine.providers.vision_qwen import QwenVLUnderstandProvider
from visual_engine.workers.primary_worker import PrimaryImageWorker
from visual_worker.worker_app import SecondaryWorkerClient


class _TestClientHttpAdapter:
    def __init__(self, tc: TestClient):
        self._tc = tc

    def post(self, path: str, **kwargs):
        return self._tc.post(path, **kwargs)

    def get(self, path: str, **kwargs):
        return self._tc.get(path, **kwargs)

    def close(self) -> None:
        pass


class TestFuturisticPolicies(unittest.TestCase):
    def test_honest_2d_only_metadata_and_permissions(self):
        self.assertEqual(VISUAL_ENGINE_RELEASE, "Futuristic Update")
        self.assertTrue(ZERO_COST_MODE)

        sam = SAM2SegmentProvider()
        self.assertFalse(sam.metadata.supports_component_decomposition)
        self.assertFalse(sam.metadata.supports_auto_rigging)
        self.assertFalse(sam.metadata.is_paid)

        vlm = QwenVLUnderstandProvider()
        self.assertFalse(vlm.metadata.is_paid)

        sec = SecurityManager()
        sec.mode = "locked"
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_ANALYZE)[0])
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_SEGMENT)[0])

        sec.mode = "normal"
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_ANALYZE)[0])
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_SEGMENT)[0])


class TestFuturisticRealGpuPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.worker = PrimaryImageWorker(allow_local_vision_fallback=True)
        cls.vlm = QwenVLUnderstandProvider(ollama_url=cls.cfg.ollama_url)
        cls.sam = SAM2SegmentProvider(sam2_dir=cls.cfg.sam2_dir)
        cls.created_jobs: list[str] = []
        cls.created_assets: list[str] = []
        cls.created_nodes: list[str] = []
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="pai_futuristic_p3_"))

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("PAI_KEEP_PHASE3_TEST_ARTIFACTS") == "1":
            return
        with session_scope(cls.cfg.postgres_url) as db:
            for jid in cls.created_jobs:
                j = db.get(VisualJob, jid)
                if j is not None:
                    db.delete(j)
            for aid in cls.created_assets:
                a = db.get(VisualAsset, aid)
                if a is not None:
                    for v in a.versions:
                        try:
                            Path(v.storage_uri).unlink(missing_ok=True)
                        except Exception:
                            pass
                    try:
                        Path(a.storage_uri).unlink(missing_ok=True)
                    except Exception:
                        pass
                    db.delete(a)
            for nid in cls.created_nodes:
                n = db.get(VisualNode, nid)
                if n is not None:
                    db.delete(n)
                for reg in db.scalars(
                    select(VisualModelRegistry).where(VisualModelRegistry.node_id == nid)
                ).all():
                    db.delete(reg)

        cls.worker.broker.purge_jobs_from_queues(cls.created_jobs)
        for nid in cls.created_nodes:
            cls.worker.broker.redis.delete(f"visual:lock:gpu:{nid}")
            cls.worker.broker.redis.delete(f"visual:queue:node:{nid}")
        for jid in cls.created_jobs:
            cls.worker.broker.redis.delete(f"visual:job:{jid}")
            cls.worker.broker.redis.delete(f"visual:cancel:{jid}")

    def _require_models(self):
        vlm_h = self.vlm.health()
        sam_h = self.sam.health()
        self.assertTrue(vlm_h.get("ok"), f"Qwen2.5-VL 3B not ready: {vlm_h}")
        self.assertTrue(sam_h.get("ok"), f"SAM 2.1 small not ready: {sam_h}")
        self.assertTrue(sam_h.get("cuda_available"), f"SAM 2.1 CUDA unavailable: {sam_h}")
        self.assertTrue(self.worker.ensure_comfyui_running(timeout_s=45.0))
        return vlm_h, sam_h

    def test_qwen_understand_sam2_segment_and_worker_fallback(self):
        vlm_h, sam_h = self._require_models()
        print("FUTURISTIC_HEALTH:", vlm_h.get("selected_model"), sam_h.get("cuda_available"))

        sec = SecurityManager()
        sec.mode = "creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        h_resp = tc.get("/api/visual/health", headers=hdr)
        self.assertEqual(h_resp.status_code, 200)
        self.assertEqual(h_resp.json()["release"], "Futuristic Update")

        # 1. Generate a centered studio product scene on HP Omen (SDXL) to inspect & segment
        gen_resp = tc.post(
            "/api/visual/images/generate",
            headers=hdr,
            json={
                "prompt": "centered close-up studio photo of a bright red ceramic mug beside a green apple on a light oak desk",
                "width": 768,
                "height": 768,
                "steps": 14,
                "enhance_prompt": False,
                "resource_profile": "balanced",
            },
        )
        self.assertEqual(gen_resp.status_code, 200)
        gen_jid = gen_resp.json()["job"]["id"]
        self.created_jobs.append(gen_jid)
        self.assertTrue(self.worker.poll_once())
        j_gen = tc.get(f"/api/visual/jobs/{gen_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_gen["status"], "completed", j_gen.get("error_message"))
        src_aid = j_gen["result_summary"]["asset_id"]
        self.created_assets.append(src_aid)

        # 2. Local Primary fallback (since secondary Lenovo device isn't updated yet): Qwen2.5-VL 3B understand
        vlm_resp = tc.post(
            "/api/visual/understand",
            headers=hdr,
            json={
                "source_asset_id": src_aid,
                "question": "Describe the objects on the desk and their colors accurately.",
            },
        )
        self.assertEqual(vlm_resp.status_code, 200)
        vlm_jid = vlm_resp.json()["job"]["id"]
        self.created_jobs.append(vlm_jid)
        self.assertTrue(self.worker.poll_once())
        j_vlm = tc.get(f"/api/visual/jobs/{vlm_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_vlm["status"], "completed", j_vlm.get("error_message"))
        vlm_sum = j_vlm["result_summary"]
        self.assertIn("qwen", vlm_sum["model_id"].lower())
        self.assertTrue(len(vlm_sum["summary"]) > 15)
        self.assertIsInstance(vlm_sum["objects"], list)
        print(
            "QWEN_VL_METRICS:",
            f"model={vlm_sum['model_id']}",
            f"duration={vlm_sum['duration_ms']}ms",
            f"vram_peak={vlm_sum['vram_peak_mb']}MB",
            f"objects={vlm_sum['objects'][:6]}",
            f"summary={vlm_sum['summary'][:120]!r}",
        )

        # 3. Local Primary fallback: SAM 2.1 small auto-segmentation + CUDA VRAM telemetry
        seg_resp = tc.post(
            "/api/visual/segment",
            headers=hdr,
            json={"source_asset_id": src_aid, "auto_everything": True, "max_masks": 10},
        )
        self.assertEqual(seg_resp.status_code, 200)
        seg_jid = seg_resp.json()["job"]["id"]
        self.created_jobs.append(seg_jid)
        self.assertTrue(self.worker.poll_once())
        j_seg = tc.get(f"/api/visual/jobs/{seg_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_seg["status"], "completed", j_seg.get("error_message"))
        seg_sum = j_seg["result_summary"]
        self.assertEqual(seg_sum["scope"], "2d_mask_only")
        self.assertFalse(seg_sum["has_3d_decomposition"])
        self.assertGreater(seg_sum["segment_count"], 0)
        if seg_sum.get("overlay_asset_id"):
            self.created_assets.append(seg_sum["overlay_asset_id"])
        for m in seg_sum.get("masks") or []:
            self.created_assets.append(m["id"])
        for c in seg_sum.get("cutouts") or []:
            self.created_assets.append(c["id"])

        first_cutout = Path(seg_sum["cutouts"][0]["storage_uri"])
        first_mask = Path(seg_sum["masks"][0]["storage_uri"])
        self.assertTrue(first_cutout.is_file())
        self.assertTrue(first_mask.is_file())
        with Image.open(first_cutout) as cim, Image.open(first_mask) as mim:
            self.assertEqual(cim.mode, "RGBA")
            self.assertEqual(mim.mode, "L")

        # Verify DB lineage relation 'segmented_from'
        with session_scope(self.cfg.postgres_url) as db:
            rels = db.scalars(
                select(VisualAssetRelation).where(
                    VisualAssetRelation.source_asset_id == src_aid,
                    VisualAssetRelation.relation_type == "segmented_from",
                )
            ).all()
            self.assertGreater(len(rels), 0)

        print(
            "SAM2_AUTO_METRICS:",
            f"segments={seg_sum['segment_count']}",
            f"cuda_peak={seg_sum.get('cuda_peak_mb')}MB",
            f"vram_after_unload={seg_sum['vram_after_unload_mb']}MB",
            f"duration={seg_sum['duration_ms']}ms",
        )

        # 4. Authenticated SecondaryWorkerClient execution (prompted center point -> HTTP+HMAC transfer)
        sec_nid = f"lenovo-sim-{uuid.uuid4().hex[:6]}"
        self.created_nodes.append(sec_nid)
        sec_worker = SecondaryWorkerClient(
            node_id=sec_nid,
            primary_url="http://127.0.0.1:8000",
            capabilities=("vlm", "segment"),
            work_dir=self.temp_dir / "sec_cache",
            http_client=_TestClientHttpAdapter(tc),
            register_default_handlers=True,
        )
        self.assertTrue(sec_worker.register_once()["ok"])

        # Prompted SAM2 center subject point & tight foreground box routed through SecondaryWorkerClient
        pt_resp = tc.post(
            "/api/visual/segment",
            headers=hdr,
            json={
                "source_asset_id": src_aid,
                "points": [[384, 430, 1]],
                "boxes": [[180, 260, 590, 650]],
                "auto_everything": False,
                "target_node_id": sec_nid,
            },
        )
        self.assertEqual(pt_resp.status_code, 200)
        pt_jid = pt_resp.json()["job"]["id"]
        self.created_jobs.append(pt_jid)
        self.assertTrue(sec_worker.poll_and_execute_once())
        j_pt = tc.get(f"/api/visual/jobs/{pt_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_pt["status"], "completed", j_pt.get("error_message"))
        pt_sum = j_pt["result_summary"]
        self.assertEqual(j_pt["assigned_node_id"], sec_nid)
        self.assertGreater(pt_sum["vram_peak_mb"], 0)
        self.assertGreater(pt_sum["duration_ms"], 0)
        self.assertEqual(pt_sum["segment_count"], 2)  # 1 point mask + 1 box mask
        if pt_sum.get("overlay_asset_id"):
            self.created_assets.append(pt_sum["overlay_asset_id"])
        for m in pt_sum.get("masks") or []:
            self.created_assets.append(m["id"])
        for c in pt_sum.get("cutouts") or []:
            self.created_assets.append(c["id"])

        print("SECONDARY_PROMPTED_SAM2:", pt_sum["segment_count"], "cuda_peak=", pt_sum.get("cuda_peak_mb"))

        # 5. Simulate secondary node disconnect -> stale reclaim -> primary fallback completes recovery
        rec_resp = tc.post(
            "/api/visual/understand",
            headers=hdr,
            json={
                "source_asset_id": src_aid,
                "question": "Name the primary object color in one sentence.",
            },
        )
        rec_jid = rec_resp.json()["job"]["id"]
        self.created_jobs.append(rec_jid)
        claimed = self.worker.broker.claim_next_job(sec_nid, ["vlm"])
        self.assertIsNotNone(claimed)
        with session_scope(self.cfg.postgres_url) as db:
            n = db.get(VisualNode, sec_nid)
            n.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        reclaimed = self.worker.broker.reclaim_stale_nodes()
        self.assertIn(sec_nid, reclaimed["offline_nodes"])
        self.assertIn(rec_jid, reclaimed["recovered_jobs"])
        # Now that secondary is offline, HP Omen primary fallback picks up & completes it!
        self.assertTrue(self.worker.poll_once())
        j_rec = tc.get(f"/api/visual/jobs/{rec_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_rec["status"], "completed", j_rec.get("error_message"))
        self.assertEqual(j_rec["assigned_node_id"], self.worker.node_id)
        # Reconnect secondary via heartbeat
        self.assertTrue(sec_worker.heartbeat_once()["ok"])
        sec_worker.stop()


if __name__ == "__main__":
    unittest.main()
