"""Phase 1 verification suite (real PostgreSQL, Redis, FastAPI, NVML/CUDA probe & worker)."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core.security import SecurityManager
from dashboard.server import DashboardServer
from visual_engine.config import ZERO_COST_MODE, ZeroCostViolationError, assert_zero_cost, get_config
from visual_engine.db.models import (
    VisualAsset,
    VisualJob,
    VisualModelRegistry,
    VisualNode,
    VisualPrompt,
    VisualUsage,
)
from visual_engine.db.session import get_engine, session_scope
from visual_engine.hardware import (
    GpuExecutionManager,
    HardwareProbe,
    HardwareSnapshot,
    ResourceProfile,
    max_single_node_vram_mb,
)
from visual_engine.nodes.assets import LocalAssetStore
from visual_engine.nodes.auth import sign_node_request, verify_node_headers
from visual_engine.permissions import (
    VISUAL_ANALYZE,
    VISUAL_CLOUD_INFER,
    VISUAL_DELETE,
    VISUAL_EDIT,
    VISUAL_EXPORT,
    VISUAL_GENERATE,
    VISUAL_RECONSTRUCT,
    VISUAL_SEGMENT,
)
from visual_engine.queue.broker import RedisVisualBroker
from visual_worker.worker_app import SecondaryWorkerClient


class _TestClientHttpAdapter:
    """Adapts FastAPI TestClient to the httpx.Client subset used by SecondaryWorkerClient."""

    def __init__(self, tc: TestClient):
        self._tc = tc

    def post(self, path: str, **kwargs):
        return self._tc.post(path, **kwargs)

    def get(self, path: str, **kwargs):
        return self._tc.get(path, **kwargs)

    def close(self) -> None:
        pass


class TestZeroCostAndHardwareManager(unittest.TestCase):
    def test_zero_cost_mode_rejects_paid_and_external_endpoints(self):
        self.assertTrue(ZERO_COST_MODE)
        for bad_provider, bad_url in (
            ("flux_pro", "https://api.bfl.ml/v1/flux-pro"),
            ("flux.2_pro", None),
            ("openai_images", "https://api.openai.com/v1/images/generations"),
            ("meshy", "https://api.meshy.ai/v2/image-to-3d"),
            ("local_custom", "https://example.com/infer"),
        ):
            with self.assertRaises(ZeroCostViolationError):
                assert_zero_cost(bad_provider, bad_url, zero_cost_mode=True)

        with self.assertRaises(ZeroCostViolationError):
            assert_zero_cost("custom_paid", "http://127.0.0.1:8188", is_paid=True, zero_cost_mode=True)

        # Loopback and LAN endpoints pass
        assert_zero_cost("comfyui_sdxl", "http://127.0.0.1:8188", zero_cost_mode=True)
        assert_zero_cost("lenovo_worker", "http://192.168.1.55:8090", zero_cost_mode=True)

    def test_real_hardware_probe_and_never_pools_vram(self):
        probe = HardwareProbe("hp-omen-primary")
        snap = probe.snapshot()
        self.assertGreater(snap.ram_total_mb, 4096)
        self.assertTrue(snap.gpu_available)
        self.assertGreater(snap.vram_total_mb, 7000)
        self.assertLessEqual(snap.vram_total_mb, 9000)

        lenovo_sim = HardwareSnapshot(
            node_id="lenovo-legion-secondary",
            hostname="lenovo",
            os_name="Windows",
            gpu_available=True,
            gpu_name="NVIDIA GeForce RTX 3050 Laptop GPU",
            vram_total_mb=8192,
            vram_free_mb=7900,
            vram_used_mb=292,
            gpu_util_pct=0.0,
            ram_total_mb=16384,
            ram_free_mb=9000,
            ram_used_mb=7384,
            cuda_available=True,
            cuda_device_count=1,
            driver_version="560.0",
        )
        # Never pool 8GB + 8GB into 16GB
        self.assertEqual(max_single_node_vram_mb([snap, lenovo_sim]), max(snap.vram_total_mb, 8192))
        self.assertLess(max_single_node_vram_mb([snap, lenovo_sim]), 12000)

    def test_exclusive_gpu_lock_unload_and_oom_profile_retry(self):
        probe = HardwareProbe("hp-omen-primary")
        mgr = GpuExecutionManager(probe)
        unload_calls: list[str] = []
        mgr.register_unload_hook("sdxl-1.0", lambda: unload_calls.append("sdxl-1.0"))

        seen_profiles: list[str] = []
        retry_events: list[tuple] = []

        def flaky_oom_task(profile: ResourceProfile, opts: dict):
            seen_profiles.append(profile.value)
            if len(seen_profiles) == 1:
                raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
            return {"ok": True, "max_dim": opts["max_dim"], "cpu_offload": opts["cpu_offload"]}

        res, metrics = mgr.run_exclusive(
            "job-oom-1",
            "sdxl-1.0",
            flaky_oom_task,
            required_vram_mb=4000,
            start_profile=ResourceProfile.HIGH,
            unload_after=True,
            on_retry=lambda n, p, e: retry_events.append((n, p.value, e)),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(seen_profiles), 2)
        self.assertEqual(metrics.attempts, 2)
        self.assertEqual(len(retry_events), 1)
        self.assertGreaterEqual(len(unload_calls), 2)
        self.assertIsNone(mgr.active_job())
        self.assertEqual(mgr.loaded_models(), [])

        # Verify exclusive GPU mutex serializes concurrent heavy jobs
        overlap_flag = False
        active_now = 0
        lock = threading.Lock()

        def exclusive_worker(prof: ResourceProfile, opts: dict):
            nonlocal overlap_flag, active_now
            with lock:
                active_now += 1
                if active_now > 1:
                    overlap_flag = True
            time.sleep(0.08)
            with lock:
                active_now -= 1
            return prof.value

        errors: list[BaseException] = []

        def run_one(jid: str):
            try:
                mgr.run_exclusive(jid, "sdxl-1.0", exclusive_worker, required_vram_mb=3000)
            except BaseException as exc:
                errors.append(exc)

        t1 = threading.Thread(target=run_one, args=("j1",))
        t2 = threading.Thread(target=run_one, args=("j2",))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(errors, [])
        self.assertFalse(overlap_flag)


class TestGranularPermissions(unittest.TestCase):
    def test_security_manager_granular_visual_gates(self):
        sec = SecurityManager()
        sec.mode = "locked"
        ok, _ = sec.is_visual_permission_allowed(VISUAL_GENERATE)
        self.assertFalse(ok)

        sec.mode = "normal"
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_GENERATE)[0])
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_ANALYZE)[0])
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_SEGMENT)[0])
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_EDIT)[0])
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_RECONSTRUCT)[0])
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_EXPORT)[0])
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_DELETE)[0])
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_CLOUD_INFER)[0])

        sec.mode = "creator_pending_voice"
        self.assertFalse(sec.is_visual_permission_allowed(VISUAL_RECONSTRUCT)[0])

        sec.mode = "creator"
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_EDIT)[0])
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_RECONSTRUCT)[0])
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_EXPORT)[0])
        self.assertTrue(sec.is_visual_permission_allowed(VISUAL_DELETE)[0])
        # Even Creator cannot bypass ZERO_COST_MODE
        self.assertFalse(
            sec.is_visual_permission_allowed(VISUAL_CLOUD_INFER, zero_cost_mode=True, cloud_authorized=True)[0]
        )


class TestDistributedPostgresRedisIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.engine = get_engine(cls.cfg.postgres_url)
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="pai_vis_p1_"))
        cls.store = LocalAssetStore(storage_root=cls.temp_dir / "assets", database_url=cls.cfg.postgres_url)
        cls.broker = RedisVisualBroker(
            redis_url=cls.cfg.redis_url,
            database_url=cls.cfg.postgres_url,
            heartbeat_timeout_s=2.0,
        )
        cls.test_nodes: list[str] = []
        cls.test_jobs: list[str] = []
        cls.test_assets: list[str] = []

    @classmethod
    def tearDownClass(cls):
        with session_scope(cls.cfg.postgres_url) as db:
            for jid in cls.test_jobs:
                j = db.get(VisualJob, jid)
                if j is not None:
                    db.delete(j)
            for aid in cls.test_assets:
                a = db.get(VisualAsset, aid)
                if a is not None:
                    try:
                        p = Path(a.storage_uri)
                        if p.is_file():
                            p.unlink()
                    except Exception:
                        pass
                    db.delete(a)
            for nid in cls.test_nodes:
                n = db.get(VisualNode, nid)
                if n is not None:
                    db.delete(n)
                regs = db.scalars(
                    select(VisualModelRegistry).where(VisualModelRegistry.node_id == nid)
                ).all()
                for r in regs:
                    db.delete(r)

        cls.broker.purge_jobs_from_queues(cls.test_jobs)
        for nid in cls.test_nodes:
            cls.broker.redis.delete(f"visual:lock:gpu:{nid}")
            cls.broker.redis.delete(f"visual:queue:node:{nid}")
        for jid in cls.test_jobs:
            cls.broker.redis.delete(f"visual:job:{jid}")
            cls.broker.redis.delete(f"visual:cancel:{jid}")

    def test_postgres_has_all_required_tables(self):
        tables = set(inspect(self.engine).get_table_names())
        expected = {
            "alembic_version",
            "visual_nodes",
            "visual_jobs",
            "visual_job_attempts",
            "visual_assets",
            "visual_asset_versions",
            "visual_prompts",
            "visual_asset_relations",
            "visual_model_registry",
            "visual_usage",
        }
        self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")

    def test_hmac_node_auth_rejects_bad_and_stale_requests(self):
        hdrs = sign_node_request("lenovo-test", "POST", "/api/nodes/heartbeat", b'{"a":1}', timestamp="1700000000")
        ok, _, reason = verify_node_headers(hdrs, "POST", "/api/nodes/heartbeat", b'{"a":1}', now_ts=1700000010.0)
        self.assertTrue(ok, reason)

        ok_tamper, _, _ = verify_node_headers(hdrs, "POST", "/api/nodes/heartbeat", b'{"a":2}', now_ts=1700000010.0)
        self.assertFalse(ok_tamper)

        ok_stale, _, _ = verify_node_headers(hdrs, "POST", "/api/nodes/heartbeat", b'{"a":1}', now_ts=1700000500.0)
        self.assertFalse(ok_stale)

    def test_end_to_end_distributed_worker_asset_cancel_and_disconnect_recovery(self):
        sec = SecurityManager()
        sec.mode = "creator"
        sec.user_label = "Creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()

        tc = TestClient(dash.app)
        login_res = tc.post("/login", json={"pin": key})
        self.assertEqual(login_res.status_code, 200)
        token = login_res.json()["token"]
        auth_hdr = {"Authorization": f"Bearer {token}"}

        # 1. Health & ZERO_COST_MODE API enforcement
        h_res = tc.get("/api/visual/health", headers=auth_hdr)
        self.assertEqual(h_res.status_code, 200)
        h_data = h_res.json()
        self.assertTrue(h_data["zero_cost_mode"])
        self.assertTrue(h_data["postgres_ok"])
        self.assertTrue(h_data["redis_ok"])
        self.assertFalse(h_data["vram_pooled"])

        bad_job = tc.post(
            "/api/visual/jobs",
            headers=auth_hdr,
            json={
                "task_type": "text_to_image",
                "provider_id": "flux.2_pro",
                "endpoint_url": "https://api.bfl.ml/v1/flux-pro",
                "raw_prompt": "test",
            },
        )
        self.assertEqual(bad_job.status_code, 403)

        # 2. Register secondary worker node
        node_id = f"lenovo-test-{uuid.uuid4().hex[:6]}"
        self.test_nodes.append(node_id)
        worker = SecondaryWorkerClient(
            node_id=node_id,
            primary_url="http://127.0.0.1:8000",
            capabilities=("segment", "mesh_3d"),
            work_dir=self.temp_dir / "worker_cache",
            http_client=_TestClientHttpAdapter(tc),
        )

        reg = worker.register_once()
        self.assertTrue(reg["ok"])

        nodes_resp = tc.get("/api/nodes", headers=auth_hdr)
        self.assertEqual(nodes_resp.status_code, 200)
        found = [n for n in nodes_resp.json()["nodes"] if n["node_id"] == node_id]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["status"], "online")

        # 3. Secure asset upload + SHA-256 verified transfer + job execution on worker
        src_bytes = b"PAI_TEST_IMAGE_PAYLOAD_12345"
        up_res = tc.post(
            "/api/assets/upload",
            headers=auth_hdr,
            files={"file": ("probe.png", src_bytes, "image/png")},
            data={"kind": "image", "label": "test_probe"},
        )
        self.assertEqual(up_res.status_code, 200)
        src_asset = up_res.json()["asset"]
        self.test_assets.append(src_asset["id"])

        def handle_segment(job_payload, report_progress, is_cancelled, prof_opts):
            local_in = worker.download_asset(job_payload["input_payload"]["asset_id"], "in.png")
            self.assertEqual(local_in.read_bytes(), src_bytes)
            report_progress(45.0, "segmenting", "Running SAM 2.1")
            out_file = worker.work_dir / "mask.png"
            out_file.write_bytes(b"MASK_BYTES_XYZ")
            uploaded = worker.upload_asset(out_file, kind="mask", job_id=job_payload["job_id"])
            self.test_assets.append(uploaded["id"])
            return {"model_id": "sam2.1_hiera_small", "mask_asset_id": uploaded["id"], "profile": prof_opts["profile"]}

        worker.register_handler("segment", handle_segment)

        sub_res = tc.post(
            "/api/visual/jobs",
            headers=auth_hdr,
            json={
                "task_type": "segment",
                "target_node_id": node_id,
                "input_payload": {"asset_id": src_asset["id"]},
                "raw_prompt": "segment subject",
            },
        )
        self.assertEqual(sub_res.status_code, 200)
        job_id = sub_res.json()["job"]["id"]
        self.test_jobs.append(job_id)

        self.assertTrue(worker.poll_and_execute_once())
        job_done = tc.get(f"/api/visual/jobs/{job_id}", headers=auth_hdr).json()["job"]
        self.assertEqual(job_done["status"], "completed")
        self.assertEqual(job_done["progress_pct"], 100.0)
        self.assertEqual(job_done["assigned_node_id"], node_id)
        self.assertEqual(job_done["result_summary"]["model_id"], "sam2.1_hiera_small")

        with session_scope(self.cfg.postgres_url) as db:
            usages = db.scalars(select(VisualUsage).where(VisualUsage.job_id == job_id)).all()
            self.assertEqual(len(usages), 1)
            self.assertTrue(usages[0].is_zero_cost)
            self.assertEqual(usages[0].cost_usd, 0.0)

        # 4. Job cancellation while queued
        sub_cancel = tc.post(
            "/api/visual/jobs",
            headers=auth_hdr,
            json={"task_type": "segment", "target_node_id": node_id, "input_payload": {"asset_id": src_asset["id"]}},
        )
        cancel_jid = sub_cancel.json()["job"]["id"]
        self.test_jobs.append(cancel_jid)
        c_res = tc.post(f"/api/visual/jobs/{cancel_jid}/cancel", headers=auth_hdr)
        self.assertEqual(c_res.status_code, 200)
        self.assertEqual(c_res.json()["job"]["status"], "cancelled")
        self.assertFalse(worker.poll_and_execute_once())

        # 5. Disconnect failure recovery & reconnection
        sub_disc = tc.post(
            "/api/visual/jobs",
            headers=auth_hdr,
            json={"task_type": "reconstruct_3d", "input_payload": {"asset_id": src_asset["id"]}},
        )
        disc_jid = sub_disc.json()["job"]["id"]
        self.test_jobs.append(disc_jid)

        # Worker claims job (running) then vanishes without completing
        claimed = self.broker.claim_next_job(node_id, ["mesh_3d"])
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["job_id"], disc_jid)

        with session_scope(self.cfg.postgres_url) as db:
            n = db.get(VisualNode, node_id)
            n.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=60)

        rec = self.broker.reclaim_stale_nodes()
        self.assertIn(node_id, rec["offline_nodes"])
        self.assertIn(disc_jid, rec["recovered_jobs"])
        requeued = tc.get(f"/api/visual/jobs/{disc_jid}", headers=auth_hdr).json()["job"]
        self.assertEqual(requeued["status"], "queued")
        self.assertEqual(requeued["stage"], "requeued_after_disconnect")

        # Worker reconnects via heartbeat
        hb = worker.heartbeat_once()
        self.assertTrue(hb["ok"])
        nodes_after = tc.get("/api/nodes", headers=auth_hdr).json()["nodes"]
        re_node = [n for n in nodes_after if n["node_id"] == node_id][0]
        self.assertEqual(re_node["status"], "online")

        # Cancel recovered job so queue stays clean
        tc.post(f"/api/visual/jobs/{disc_jid}/cancel", headers=auth_hdr)
        worker.stop()


if __name__ == "__main__":
    unittest.main()
