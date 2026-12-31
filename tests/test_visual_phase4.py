"""Phase 4 verification suite: TripoSR/SF3D 3D reconstruction, Blender validation & Three.js preview."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core.security import SecurityManager
from dashboard.server import DashboardServer
from visual_engine.config import ZERO_COST_MODE, get_config
from visual_engine.db.models import VisualAsset, VisualAssetRelation, VisualJob, VisualModelRegistry, VisualNode
from visual_engine.db.session import session_scope
from visual_engine.providers.blender_proc import BlenderMeshProcessor
from visual_engine.providers.recon_3d import ZeroCost3DReconProvider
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


class TestPhase4HonestyAndWorkspace(unittest.TestCase):
    def test_providers_never_falsely_claim_rigging_or_semantic_parts(self):
        self.assertTrue(ZERO_COST_MODE)
        recon = ZeroCost3DReconProvider()
        blender = BlenderMeshProcessor()
        self.assertFalse(recon.metadata.supports_component_decomposition)
        self.assertFalse(recon.metadata.supports_auto_rigging)
        self.assertFalse(recon.metadata.is_paid)
        self.assertFalse(blender.metadata.supports_component_decomposition)
        self.assertFalse(blender.metadata.supports_auto_rigging)
        self.assertFalse(blender.metadata.is_paid)

    def test_threejs_offline_assets_and_biometric_gate(self):
        sec = SecurityManager()
        sec.mode = "normal"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 3D reconstruction requires Creator biometric tier
        r_denied = tc.post(
            "/api/visual/3d/reconstruct",
            headers=hdr,
            json={"source_asset_id": "dummy"},
        )
        self.assertEqual(r_denied.status_code, 403)

        # Static offline Three.js bundle & viewer must serve HTTP 200 without external CDNs
        for p, expected_mime in (
            ("/visual", "text/html"),
            ("/visual-static/workspace.js", "application/javascript"),
            ("/visual-static/vendor/three.module.js", "application/javascript"),
            ("/visual-static/vendor/three.core.js", "application/javascript"),
            ("/visual-static/vendor/controls/OrbitControls.js", "application/javascript"),
            ("/visual-static/vendor/loaders/GLTFLoader.js", "application/javascript"),
            ("/visual-static/vendor/utils/BufferGeometryUtils.js", "application/javascript"),
            ("/visual-static/vendor/utils/SkeletonUtils.js", "application/javascript"),
        ):
            res = tc.get(p)
            self.assertEqual(res.status_code, 200, f"{p} returned {res.status_code}")
            self.assertIn(expected_mime, res.headers.get("content-type", ""))
            if p.endswith(".html") or p.endswith("workspace.js"):
                self.assertNotIn("https://", res.text.lower())

        trav = tc.get("/visual-static/../../secrets.txt")
        self.assertEqual(trav.status_code, 404)


class TestPhase4RealGpuTripoSRAndBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.worker = PrimaryImageWorker(allow_local_vision_fallback=True)
        cls.recon = ZeroCost3DReconProvider()
        cls.blender = BlenderMeshProcessor(blender_exe=cls.cfg.blender_exe)
        cls.created_jobs: list[str] = []
        cls.created_assets: list[str] = []
        cls.created_nodes: list[str] = []
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="pai_phase4_"))

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("PAI_KEEP_PHASE4_TEST_ARTIFACTS") == "1":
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

    def test_real_sdxl_to_triposr_blender_glb_hierarchy_and_exports(self):
        rh = self.recon.health()
        bh = self.blender.health()
        self.assertTrue(rh.get("triposr_ready"), f"TripoSR not ready: {rh}")
        self.assertTrue(rh.get("cuda_available"), f"TripoSR CUDA unavailable: {rh}")
        self.assertTrue(bh.get("ok"), f"Blender not ready: {bh}")
        self.assertTrue(self.worker.ensure_comfyui_running(timeout_s=45.0))
        print("PHASE4_HEALTH:", "sf3d=", rh.get("sf3d_ready"), rh.get("sf3d_status"), "triposr=", rh.get("triposr_ready"), "blender=", bh.get("version"))

        sec = SecurityManager()
        sec.mode = "creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Generate clean single-object studio shot via ComfyUI SDXL
        gen_resp = tc.post(
            "/api/visual/images/generate",
            headers=hdr,
            json={
                "prompt": "isolated single ceramic coffee mug centered on clean white studio backdrop, studio product lighting",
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

        # 2. Image-to-3D Reconstruction (TripoSR GPU + Blender headless validation & GLB)
        r3d_resp = tc.post(
            "/api/visual/3d/reconstruct",
            headers=hdr,
            json={
                "source_asset_id": src_aid,
                "mc_resolution": 224,
                "export_formats": ["glb"],
                "separate_islands": True,
                "fallback_allowed": True,
            },
        )
        self.assertEqual(r3d_resp.status_code, 200)
        r3d_jid = r3d_resp.json()["job"]["id"]
        self.created_jobs.append(r3d_jid)
        self.assertTrue(self.worker.poll_once())
        j_3d = tc.get(f"/api/visual/jobs/{r3d_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_3d["status"], "completed", j_3d.get("error_message"))
        s3d = j_3d["result_summary"]
        self.assertFalse(s3d["has_rigging"])
        self.assertFalse(s3d["has_semantic_decomposition"])
        self.assertEqual(s3d["decomposition_method"], "geometric_connected_islands_only")
        self.assertGreater(s3d["vram_peak_mb"], 400)
        self.assertLess(s3d["vram_after_unload_mb"], 700)

        glb_aid = s3d["asset_id"]
        for info in (s3d.get("exports") or {}).values():
            self.created_assets.append(info["id"])
        glb_path = Path(s3d["storage_uri"])
        self.assertTrue(glb_path.is_file())
        self.assertGreater(glb_path.stat().st_size, 50_000)
        self.assertEqual(glb_path.read_bytes()[:4], b"glTF")
        print(
            "TRIPOSR_BLENDER_METRICS:",
            f"model={s3d['model_id']}",
            f"vram_peak={s3d['vram_peak_mb']}MB",
            f"vram_after_unload={s3d['vram_after_unload_mb']}MB",
            f"duration={s3d['duration_ms']}ms",
            f"verts={s3d['validation'].get('vertex_count')}",
            f"faces={s3d['validation'].get('face_count')}",
            f"islands={s3d['validation'].get('connected_islands')}",
            f"glb_bytes={glb_path.stat().st_size}",
        )

        # Verify hierarchy API & PostgreSQL lineage relation
        hier = tc.get(f"/api/visual/3d/hierarchy/{glb_aid}", headers=hdr).json()
        self.assertEqual(hier["asset_id"], glb_aid)
        self.assertFalse(hier["has_rigging"])
        self.assertGreater(len(hier["hierarchy"]), 0)
        self.assertEqual(hier["hierarchy"][0]["decomposition_scope"], "geometric_connected_islands_only")
        with session_scope(self.cfg.postgres_url) as db:
            rels = db.scalars(
                select(VisualAssetRelation).where(
                    VisualAssetRelation.source_asset_id == src_aid,
                    VisualAssetRelation.relation_type == "reconstructed_from",
                )
            ).all()
            self.assertGreater(len(rels), 0)

        # Verify GLB download works for Three.js GLTFLoader
        dl = tc.get(f"/api/assets/{glb_aid}/download", headers=hdr)
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.content[:4], b"glTF")

        # 3. SecondaryWorkerClient headless Blender multi-format decimation & export (GLB + OBJ + STL)
        sec_nid = f"lenovo-3d-sim-{uuid.uuid4().hex[:6]}"
        self.created_nodes.append(sec_nid)
        sec_worker = SecondaryWorkerClient(
            node_id=sec_nid,
            primary_url="http://127.0.0.1:8000",
            capabilities=("mesh_proc",),
            work_dir=self.temp_dir / "sec_3d_cache",
            http_client=_TestClientHttpAdapter(tc),
            register_default_handlers=True,
        )
        self.assertTrue(sec_worker.register_once()["ok"])

        exp_resp = tc.post(
            "/api/visual/3d/export",
            headers=hdr,
            json={
                "source_asset_id": glb_aid,
                "operations": ["validate", "normalize", "separate_islands"],
                "export_formats": ["glb", "obj", "stl"],
                "target_faces": 8000,
                "target_node_id": sec_nid,
            },
        )
        self.assertEqual(exp_resp.status_code, 200)
        exp_jid = exp_resp.json()["job"]["id"]
        self.created_jobs.append(exp_jid)
        self.assertTrue(sec_worker.poll_and_execute_once())
        j_exp = tc.get(f"/api/visual/jobs/{exp_jid}", headers=hdr).json()["job"]
        self.assertEqual(j_exp["status"], "completed", j_exp.get("error_message"))
        sexp = j_exp["result_summary"]
        self.assertEqual(j_exp["assigned_node_id"], sec_nid)
        for fmt in ("glb", "obj", "stl"):
            self.assertIn(fmt, sexp["exports"])
            exp_p = Path(sexp["exports"][fmt]["storage_uri"])
            self.assertTrue(exp_p.is_file(), f"Missing {fmt} export: {exp_p}")
            self.assertGreater(exp_p.stat().st_size, 1000)
            self.created_assets.append(sexp["exports"][fmt]["id"])
        self.assertLessEqual(sexp["validation"]["face_count"], 8500)
        print("BLENDER_EXPORT_METRICS:", sexp["validation"], "formats=", list(sexp["exports"].keys()))
        sec_worker.stop()


if __name__ == "__main__":
    unittest.main()
