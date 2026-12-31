"""Phase 6 validation suite: OOM stress, security/HMAC/delete audit & 10-point Zero-Cost acceptance."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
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

from core import security_vault
from core.security import SecurityManager
from dashboard.server import DashboardServer
from visual_engine.config import ZERO_COST_MODE, get_config
from visual_engine.db.models import (
    VisualAsset,
    VisualAssetRelation,
    VisualJob,
    VisualModelRegistry,
    VisualNode,
)
from visual_engine.db.session import session_scope
from visual_engine.hardware import (
    GpuExecutionManager,
    HardwareProbe,
    HardwareSnapshot,
    ResourceProfile,
    max_single_node_vram_mb,
)
from visual_engine.nodes.auth import sign_node_request, verify_node_headers
from visual_engine.permissions import (
    ALL_VISUAL_PERMISSIONS,
    CREATOR_VISUAL_PERMISSIONS,
    NORMAL_VISUAL_PERMISSIONS,
    VISUAL_CLOUD_INFER,
    VISUAL_DELETE,
    check_visual_permission,
)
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


class TestPhase6OomSecurityAndAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.worker = PrimaryImageWorker(allow_local_vision_fallback=True)
        cls.created_assets: list[str] = []

    @classmethod
    def tearDownClass(cls):
        with session_scope(cls.cfg.postgres_url) as db:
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

    def test_exclusive_gpu_concurrency_oom_downgrade_and_vram_isolation(self):
        probe = HardwareProbe("hp-omen-primary")
        mgr = GpuExecutionManager(probe)
        unloaded_calls: list[str] = []
        mgr.register_unload_hook("stress_model", lambda: unloaded_calls.append("unloaded"))

        # 1. Verify strict mutual exclusion under concurrent heavy GPU requests
        active_lock = threading.Lock()
        active_cnt = 0
        max_seen = 0

        def _worker_task(idx: int):
            def _fn(prof: ResourceProfile, opts: dict):
                nonlocal active_cnt, max_seen
                with active_lock:
                    active_cnt += 1
                    max_seen = max(max_seen, active_cnt)
                time.sleep(0.12)
                with active_lock:
                    active_cnt -= 1
                return idx

            return mgr.run_exclusive(f"conc-{idx}", "stress_model", _fn, required_vram_mb=4500)

        t1 = threading.Thread(target=_worker_task, args=(1,))
        t2 = threading.Thread(target=_worker_task, args=(2,))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(max_seen, 1, "Two GPU-heavy jobs executed concurrently!")

        # 2. Verify OOM triggers model unload and downgrades profile cleanly
        tried_profiles: list[ResourceProfile] = []
        retries: list[tuple[int, ResourceProfile]] = []

        def _oom_then_pass(prof: ResourceProfile, opts: dict):
            tried_profiles.append(prof)
            if prof in (ResourceProfile.HIGH, ResourceProfile.BALANCED):
                raise RuntimeError("CUDA out of memory. Tried to allocate 2048 MiB")
            return f"ok:{prof.value}"

        res, metrics = mgr.run_exclusive(
            "oom-stress-1",
            "stress_model",
            _oom_then_pass,
            required_vram_mb=4000,
            start_profile=ResourceProfile.HIGH,
            unload_after=True,
            on_retry=lambda n, nxt, _e: retries.append((n, nxt)),
        )
        self.assertTrue(res.startswith("ok:"))
        self.assertIn(metrics.profile, (ResourceProfile.LOW_VRAM, ResourceProfile.CPU_OFFLOAD))
        self.assertGreaterEqual(metrics.attempts, 2)
        self.assertTrue(metrics.cpu_offload_used)
        self.assertGreaterEqual(len(unloaded_calls), 2)

        # 3. Never pool two independent 8 GB GPUs into 16 GB
        fake_dual = [
            HardwareSnapshot(
                node_id="hp-omen", hostname="omen", os_name="Windows",
                gpu_available=True, gpu_name="RTX 5050", vram_total_mb=8151,
                vram_free_mb=7000, vram_used_mb=1151, gpu_util_pct=5.0,
                ram_total_mb=24000, ram_free_mb=16000, ram_used_mb=8000,
                cuda_available=True, cuda_device_count=1, driver_version="572.0",
            ),
            {"node_id": "lenovo-3050", "vram_total_mb": 8192},
        ]
        self.assertEqual(max_single_node_vram_mb(fake_dual), 8192)

    def test_all_ten_permissions_hmac_replay_traversal_and_asset_delete(self):
        self.assertTrue(ZERO_COST_MODE)

        class _SecStub:
            def __init__(self, mode: str):
                self.mode = mode

        # Matrix test across all 10 permissions x 6 security modes
        for mode in ("locked", "unconfigured", "normal", "creator_pending_voice", "voice_mismatch", "creator"):
            s = _SecStub(mode)
            for perm in ALL_VISUAL_PERMISSIONS:
                dec = check_visual_permission(s, perm, zero_cost_mode=True)
                if perm == VISUAL_CLOUD_INFER:
                    self.assertFalse(dec.allowed, f"ZERO_COST_MODE must always block cloud infer in {mode}")
                elif mode == "locked":
                    self.assertFalse(dec.allowed, f"Locked mode must deny {perm}")
                elif mode == "creator":
                    self.assertTrue(dec.allowed, f"Creator mode must allow {perm}")
                    self.assertEqual(dec.requires_confirmation, perm == VISUAL_DELETE)
                elif mode in ("normal", "creator_pending_voice", "voice_mismatch"):
                    self.assertEqual(dec.allowed, perm in NORMAL_VISUAL_PERMISSIONS)

        # HMAC anti-replay & tamper tests
        hdrs = sign_node_request("lenovo-audit", "POST", "/api/nodes/heartbeat", b'{"node_id":"lenovo-audit"}')
        ok_good, nid, _ = verify_node_headers(hdrs, "POST", "/api/nodes/heartbeat", b'{"node_id":"lenovo-audit"}')
        self.assertTrue(ok_good)
        self.assertEqual(nid, "lenovo-audit")

        ok_tamper, _, _ = verify_node_headers(hdrs, "POST", "/api/nodes/heartbeat", b'{"node_id":"evil"}')
        self.assertFalse(ok_tamper)
        ok_method, _, _ = verify_node_headers(hdrs, "GET", "/api/nodes/heartbeat", b'{"node_id":"lenovo-audit"}')
        self.assertFalse(ok_method)

        stale_hdrs = dict(hdrs)
        stale_hdrs["x-pai-timestamp"] = str(int(time.time()) - 999)
        ok_stale, _, _ = verify_node_headers(stale_hdrs, "POST", "/api/nodes/heartbeat", b'{"node_id":"lenovo-audit"}')
        self.assertFalse(ok_stale)

        # Creator biometric tier + explicit ?confirm=true check on DELETE /api/visual/assets/{id}
        sec = SecurityManager()
        sec.mode = "creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        up = tc.post(
            "/api/assets/upload",
            headers=hdr,
            files={"file": ("audit_tiny.png", b"\x89PNG\r\n\x1a\nFAKEPNG", "image/png")},
            data={"kind": "image", "label": "phase6_delete_test"},
        )
        self.assertEqual(up.status_code, 200)
        aid = up.json()["asset"]["id"]
        self.created_assets.append(aid)

        # Normal user cannot delete
        sec.mode = "normal"
        r_forbid = tc.delete(f"/api/visual/assets/{aid}?confirm=true", headers=hdr)
        self.assertEqual(r_forbid.status_code, 403)

        # Creator without ?confirm=true gets 409 confirmation gate
        sec.mode = "creator"
        r_need_confirm = tc.delete(f"/api/visual/assets/{aid}", headers=hdr)
        self.assertEqual(r_need_confirm.status_code, 409)

        # Creator with ?confirm=true deletes asset & purges binary file
        r_del = tc.delete(f"/api/visual/assets/{aid}?confirm=true", headers=hdr)
        self.assertEqual(r_del.status_code, 200)
        self.assertTrue(r_del.json()["deleted"])
        self.assertEqual(tc.get(f"/api/assets/{aid}/download", headers=hdr).status_code, 404)

        # Zero secret/CDN leaks & path-traversal rejection
        for p in ("/visual", "/visual-static/workspace.js", "/api/visual/health", "/api/visual/nodes"):
            resp = tc.get(p, headers=hdr)
            self.assertEqual(resp.status_code, 200)
            low = resp.text.lower()
            self.assertNotIn("https://", low)
            self.assertNotIn("pai_visual_node_secret", low)
        self.assertEqual(tc.get("/visual-static/../../config/api_keys.json").status_code, 404)

        # SecurityVault integrity manifest must never report mismatch or bad_signature
        ok_sig, rep_sig = security_vault.verify_integrity_manifest()
        self.assertTrue(ok_sig, f"SecurityVault integrity failed: {rep_sig}")
        print("PHASE6_VAULT_STATUS:", rep_sig.get("status"))


class TestPhase6Full10PointAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.worker = PrimaryImageWorker(allow_local_vision_fallback=True)
        cls.created_jobs: list[str] = []
        cls.created_assets: list[str] = []
        cls.created_nodes: list[str] = []
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="pai_phase6_acc_"))

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("PAI_KEEP_PHASE6_TEST_ARTIFACTS") == "1":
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

    def test_all_10_zero_cost_acceptance_criteria_and_cancel_recovery(self):
        self.assertTrue(self.worker.ensure_comfyui_running(timeout_s=45.0))
        sec = SecurityManager()
        sec.mode = "creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # [1/10] Real local zero-cost image generation (ComfyUI + SDXL 1.0)
        g = tc.post(
            "/api/visual/images/generate",
            headers=hdr,
            json={
                "prompt": "clean studio product shot of a brass pocket compass on oak table",
                "width": 768,
                "height": 768,
                "steps": 14,
                "enhance_prompt": False,
                "resource_profile": "balanced",
            },
        ).json()["job"]
        self.created_jobs.append(g["id"])
        self.assertTrue(self.worker.poll_once())
        jg = tc.get(f"/api/visual/jobs/{g['id']}", headers=hdr).json()["job"]
        self.assertEqual(jg["status"], "completed", jg.get("error_message"))
        aid_img = jg["result_summary"]["asset_id"]
        self.created_assets.append(aid_img)
        print("[ACCEPTANCE 1/10] OK: Zero-cost SDXL image", jg["result_summary"]["vram_peak_mb"], "MB")

        # [2/10] Real image editing (img2img history append + remove-bg RGBA)
        ed = tc.post(
            "/api/visual/images/edit",
            headers=hdr,
            json={
                "source_asset_id": aid_img,
                "prompt": "polished brass pocket compass with warm sunset reflection",
                "denoise": 0.45,
                "steps": 12,
                "enhance_prompt": False,
                "append_version": True,
            },
        ).json()["job"]
        self.created_jobs.append(ed["id"])
        self.assertTrue(self.worker.poll_once())
        jed = tc.get(f"/api/visual/jobs/{ed['id']}", headers=hdr).json()["job"]
        self.assertEqual(jed["status"], "completed", jed.get("error_message"))
        bg = tc.post(
            "/api/visual/images/remove-bg",
            headers=hdr,
            json={"source_asset_id": aid_img, "append_version": False},
        ).json()["job"]
        self.created_jobs.append(bg["id"])
        self.assertTrue(self.worker.poll_once())
        jbg = tc.get(f"/api/visual/jobs/{bg['id']}", headers=hdr).json()["job"]
        self.assertEqual(jbg["status"], "completed", jbg.get("error_message"))
        for a in jbg["result_summary"]["assets"]:
            self.created_assets.append(a["id"])
        print("[ACCEPTANCE 2/10] OK: img2img history + remove-bg RGBA")

        # [3/10] Object segmentation (SAM 2.1 small)
        seg = tc.post(
            "/api/visual/segment",
            headers=hdr,
            json={"source_asset_id": aid_img, "auto_everything": True, "max_masks": 6},
        ).json()["job"]
        self.created_jobs.append(seg["id"])
        self.assertTrue(self.worker.poll_once())
        jseg = tc.get(f"/api/visual/jobs/{seg['id']}", headers=hdr).json()["job"]
        self.assertEqual(jseg["status"], "completed", jseg.get("error_message"))
        s_seg = jseg["result_summary"]
        if s_seg.get("overlay_asset_id"):
            self.created_assets.append(s_seg["overlay_asset_id"])
        for x in (s_seg.get("masks") or []) + (s_seg.get("cutouts") or []):
            self.created_assets.append(x["id"])
        self.assertGreater(s_seg["segment_count"], 0)
        print("[ACCEPTANCE 3/10] OK: SAM 2.1 segments=", s_seg["segment_count"])

        # [4/10] Image understanding (Qwen2.5-VL 3B)
        vlm = tc.post(
            "/api/visual/understand",
            headers=hdr,
            json={"source_asset_id": aid_img, "question": "Name the main object and material."},
        ).json()["job"]
        self.created_jobs.append(vlm["id"])
        self.assertTrue(self.worker.poll_once())
        jvlm = tc.get(f"/api/visual/jobs/{vlm['id']}", headers=hdr).json()["job"]
        self.assertEqual(jvlm["status"], "completed", jvlm.get("error_message"))
        self.assertTrue(len(jvlm["result_summary"]["summary"]) > 10)
        print("[ACCEPTANCE 4/10] OK: Qwen2.5-VL summary=", repr(jvlm["result_summary"]["summary"][:80]))

        # [5/10] & [6/10] Image-to-3D reconstruction + Valid GLB export + [7/10] Interactive preview API
        r3d = tc.post(
            "/api/visual/3d/reconstruct",
            headers=hdr,
            json={"source_asset_id": aid_img, "mc_resolution": 192, "export_formats": ["glb"]},
        ).json()["job"]
        self.created_jobs.append(r3d["id"])
        self.assertTrue(self.worker.poll_once())
        j3d = tc.get(f"/api/visual/jobs/{r3d['id']}", headers=hdr).json()["job"]
        self.assertEqual(j3d["status"], "completed", j3d.get("error_message"))
        for info in (j3d["result_summary"].get("exports") or {}).values():
            self.created_assets.append(info["id"])
        glb_id = j3d["result_summary"]["asset_id"]
        self.assertEqual(tc.get(f"/api/assets/{glb_id}/download", headers=hdr).content[:4], b"glTF")
        self.assertEqual(tc.get(f"/api/visual/3d/hierarchy/{glb_id}", headers=hdr).status_code, 200)
        self.assertEqual(tc.get("/visual").status_code, 200)
        print("[ACCEPTANCE 5-7/10] OK: TripoSR GLB + Blender valid + /visual Three.js ready")

        # [8/10], [9/10], [10/10] Dual-machine HMAC worker, cancel & disconnect recovery
        sec_nid = f"lenovo-acc-{uuid.uuid4().hex[:6]}"
        self.created_nodes.append(sec_nid)
        sec_w = SecondaryWorkerClient(
            node_id=sec_nid,
            primary_url="http://127.0.0.1:8000",
            capabilities=("mesh_proc", "vlm"),
            work_dir=self.temp_dir / "sec_acc",
            http_client=_TestClientHttpAdapter(tc),
            register_default_handlers=True,
        )
        self.assertTrue(sec_w.register_once()["ok"])
        try:
            # Dual-machine targeted Blender multi-format export
            exp = tc.post(
                "/api/visual/3d/export",
                headers=hdr,
                json={
                    "source_asset_id": glb_id,
                    "export_formats": ["glb", "stl"],
                    "target_faces": 6000,
                    "target_node_id": sec_nid,
                },
            ).json()["job"]
            self.created_jobs.append(exp["id"])
            self.assertTrue(sec_w.poll_and_execute_once())
            jexp = tc.get(f"/api/visual/jobs/{exp['id']}", headers=hdr).json()["job"]
            self.assertEqual(jexp["status"], "completed", jexp.get("error_message"))
            self.assertEqual(jexp["assigned_node_id"], sec_nid)
            for info in (jexp["result_summary"].get("exports") or {}).values():
                self.created_assets.append(info["id"])

            # Job cancellation before/during claim
            cjob = tc.post(
                "/api/visual/3d/export",
                headers=hdr,
                json={"source_asset_id": glb_id, "export_formats": ["glb"], "target_node_id": sec_nid},
            ).json()["job"]
            self.created_jobs.append(cjob["id"])
            self.assertEqual(tc.post(f"/api/visual/jobs/{cjob['id']}/cancel", headers=hdr).status_code, 200)
            self.assertFalse(sec_w.poll_and_execute_once())
            jc = tc.get(f"/api/visual/jobs/{cjob['id']}", headers=hdr).json()["job"]
            self.assertEqual(jc["status"], "cancelled")

            # Resource-aware scheduling health check
            vh = tc.get("/api/visual/health", headers=hdr).json()
            self.assertFalse(vh["vram_pooled"])
            self.assertLessEqual(vh["max_single_node_vram_mb"], 9000)

            # Secondary disconnect -> stale reclaim -> Primary fallback -> Reconnect
            rjob = tc.post(
                "/api/visual/understand",
                headers=hdr,
                json={"source_asset_id": aid_img, "question": "What is the primary color?"},
            ).json()["job"]
            self.created_jobs.append(rjob["id"])
            claimed = self.worker.broker.claim_next_job(sec_nid, ["vlm"])
            self.assertIsNotNone(claimed)
            with session_scope(self.cfg.postgres_url) as db:
                n = db.get(VisualNode, sec_nid)
                n.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=90)
            reclaimed = self.worker.broker.reclaim_stale_nodes()
            self.assertIn(sec_nid, reclaimed["offline_nodes"])
            self.assertIn(rjob["id"], reclaimed["recovered_jobs"])
            self.assertTrue(self.worker.poll_once())
            jr = tc.get(f"/api/visual/jobs/{rjob['id']}", headers=hdr).json()["job"]
            self.assertEqual(jr["status"], "completed", jr.get("error_message"))
            self.assertEqual(jr["assigned_node_id"], self.worker.node_id)
            self.assertTrue(sec_w.heartbeat_once()["ok"])
            print("[ACCEPTANCE 8-10/10] OK: Dual-node assign, cancel, unpooled VRAM & disconnect recovery!")
        finally:
            sec_w.stop()


if __name__ == "__main__":
    unittest.main()
