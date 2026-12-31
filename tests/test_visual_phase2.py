"""Phase 2 verification suite: local ComfyUI + SDXL 1.0, img2img, inpaint, bg_remove, upscale & history."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core import holo_3d_viewer
from core.security import SecurityManager
from dashboard.server import DashboardServer
from visual_engine.config import get_config
from visual_engine.db.models import VisualAsset, VisualJob
from visual_engine.db.session import session_scope
from visual_engine.nodes.assets import LocalAssetStore
from visual_engine.prompts import infer_style_intent, optimize_prompt_local
from visual_engine.providers.comfyui import ComfyUIImageProvider
from visual_engine.queue.broker import RedisVisualBroker
from visual_engine.workers.primary_worker import PrimaryImageWorker


class TestPromptIntentAndRendererPolicy(unittest.TestCase):
    def test_prompt_optimizer_preserves_user_intent_without_forced_neon(self):
        self.assertEqual(infer_style_intent("a photorealistic espresso cup on oak wood"), "photorealistic")
        self.assertEqual(infer_style_intent("watercolor cottage in spring"), "illustration")
        self.assertEqual(infer_style_intent("holographic CAD blueprint of a turbine"), "technical_hologram")

        res = optimize_prompt_local(
            "a realistic red apple on a ceramic plate",
            use_ollama=False,
        )
        low = res.enhanced_prompt.lower()
        self.assertNotIn("neon", low)
        self.assertNotIn("wireframe", low)
        self.assertNotIn("cyan", low)
        self.assertNotIn("hologram", low)

    def test_procedural_renderer_is_opt_in_only(self):
        out_path, mode = holo_3d_viewer.generate_holo_image(
            "turbine rotor CAD diagnostic",
            renderer="procedural_tech",
        )
        try:
            self.assertEqual(mode, "procedural_tech")
            self.assertTrue(out_path.is_file())
        finally:
            out_path.unlink(missing_ok=True)


class TestComfyUIRealGpuPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.provider = ComfyUIImageProvider(base_url=cls.cfg.comfyui_url, comfyui_dir=cls.cfg.comfyui_dir)
        cls.worker = PrimaryImageWorker(provider=cls.provider)
        cls.created_jobs: list[str] = []
        cls.created_assets: list[str] = []

    @classmethod
    def tearDownClass(cls):
        # Clean up test DB artifacts while keeping real visual proof files if requested
        if os.environ.get("PAI_KEEP_PHASE2_TEST_ARTIFACTS") == "1":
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

    def _require_comfy_and_checkpoints(self):
        if not self.worker.ensure_comfyui_running(timeout_s=45.0):
            self.fail("ComfyUI is not reachable on 127.0.0.1:8188")
        h = self.provider.health()
        if not h.get("checkpoints"):
            self.fail("No diffusion checkpoints installed in ComfyUI models/checkpoints")
        return h

    def test_real_sdxl_generate_refine_inpaint_bg_remove_upscale_and_history(self):
        h = self._require_comfy_and_checkpoints()
        print("COMFY_HEALTH_MODELS:", h.get("checkpoints"), "UPSCALERS:", h.get("upscale_models"))

        sec = SecurityManager()
        sec.mode = "creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Real Text-to-Image via API -> Worker -> ComfyUI SDXL
        gen_resp = tc.post(
            "/api/visual/images/generate",
            headers=hdr,
            json={
                "prompt": "a matte ceramic coffee mug on a warm wooden desk, soft natural daylight",
                "width": 768,
                "height": 768,
                "steps": 14,
                "enhance_prompt": False,
                "resource_profile": "balanced",
            },
        )
        self.assertEqual(gen_resp.status_code, 200)
        jid1 = gen_resp.json()["job"]["id"]
        self.created_jobs.append(jid1)
        self.assertTrue(self.worker.poll_once())

        j1 = tc.get(f"/api/visual/jobs/{jid1}", headers=hdr).json()["job"]
        self.assertEqual(j1["status"], "completed", j1.get("error_message"))
        aid1 = j1["result_summary"]["asset_id"]
        self.created_assets.append(aid1)
        self.assertEqual(j1["result_summary"]["preview_status"], "preview_ready")
        print(
            "TEXT2IMG_METRICS:",
            f"model={j1['result_summary']['model_id']}",
            f"vram_peak={j1['result_summary']['vram_peak_mb']}MB",
            f"vram_after_unload={j1['result_summary']['vram_after_unload_mb']}MB",
            f"duration={j1['result_summary']['duration_ms']}ms",
        )
        gen_file = Path(j1["result_summary"]["storage_uri"])
        self.assertTrue(gen_file.is_file())
        with Image.open(gen_file) as im:
            self.assertEqual(im.size, (768, 768))

        # 2. Image-to-Image refinement (version 2 appended to asset history!)
        edit_resp = tc.post(
            "/api/visual/images/edit",
            headers=hdr,
            json={
                "source_asset_id": aid1,
                "prompt": "a matte ceramic coffee mug on a warm wooden desk with rising steam, golden sunlight",
                "denoise": 0.45,
                "steps": 12,
                "append_version": True,
                "enhance_prompt": False,
            },
        )
        self.assertEqual(edit_resp.status_code, 200)
        jid2 = edit_resp.json()["job"]["id"]
        self.created_jobs.append(jid2)
        self.assertTrue(self.worker.poll_once())
        j2 = tc.get(f"/api/visual/jobs/{jid2}", headers=hdr).json()["job"]
        self.assertEqual(j2["status"], "completed", j2.get("error_message"))

        hist = tc.get(f"/api/visual/assets/{aid1}/history", headers=hdr).json()["history"]
        self.assertEqual(len(hist["versions"]), 2)
        self.assertEqual([v["version_num"] for v in hist["versions"]], [1, 2])

        # Promote preview to finalized asset
        prom = tc.post(f"/api/visual/assets/{aid1}/promote", headers=hdr)
        self.assertEqual(prom.status_code, 200)
        self.assertEqual(prom.json()["asset"]["metadata"]["preview_status"], "promoted")

        # 3. Real Masked Inpainting
        mask_img = Image.new("L", (768, 768), 0)
        ImageDraw.Draw(mask_img).ellipse((250, 250, 520, 520), fill=255)
        tmp_mask = Path(tempfile.gettempdir()) / "pai_test_mask.png"
        mask_img.save(tmp_mask, "PNG")
        try:
            up_m = tc.post(
                "/api/assets/upload",
                headers=hdr,
                files={"file": ("mask.png", tmp_mask.read_bytes(), "image/png")},
                data={"kind": "mask", "label": "inpaint_mask"},
            )
            mask_aid = up_m.json()["asset"]["id"]
            self.created_assets.append(mask_aid)
        finally:
            tmp_mask.unlink(missing_ok=True)

        inp_resp = tc.post(
            "/api/visual/images/inpaint",
            headers=hdr,
            json={
                "source_asset_id": aid1,
                "mask_asset_id": mask_aid,
                "prompt": "a blue glazed teacup",
                "denoise": 0.85,
                "steps": 12,
                "append_version": False,
            },
        )
        self.assertEqual(inp_resp.status_code, 200)
        jid3 = inp_resp.json()["job"]["id"]
        self.created_jobs.append(jid3)
        self.assertTrue(self.worker.poll_once())
        j3 = tc.get(f"/api/visual/jobs/{jid3}", headers=hdr).json()["job"]
        self.assertEqual(j3["status"], "completed", j3.get("error_message"))
        self.created_assets.append(j3["result_summary"]["asset_id"])

        # 4. Real Background Removal (RGBA cutout + alpha mask)
        bg_resp = tc.post(
            "/api/visual/images/remove-bg",
            headers=hdr,
            json={"source_asset_id": aid1, "append_version": False},
        )
        self.assertEqual(bg_resp.status_code, 200)
        jid4 = bg_resp.json()["job"]["id"]
        self.created_jobs.append(jid4)
        self.assertTrue(self.worker.poll_once())
        j4 = tc.get(f"/api/visual/jobs/{jid4}", headers=hdr).json()["job"]
        self.assertEqual(j4["status"], "completed", j4.get("error_message"))
        for a in j4["result_summary"]["assets"]:
            self.created_assets.append(a["id"])
        with Image.open(j4["result_summary"]["storage_uri"]) as cutout:
            self.assertEqual(cutout.mode, "RGBA")

        # 5. Real Upscaling (if upscale model installed)
        if h.get("upscale_models"):
            up_resp = tc.post(
                "/api/visual/images/upscale",
                headers=hdr,
                json={"source_asset_id": aid1, "append_version": False},
            )
            self.assertEqual(up_resp.status_code, 200)
            jid5 = up_resp.json()["job"]["id"]
            self.created_jobs.append(jid5)
            self.assertTrue(self.worker.poll_once())
            j5 = tc.get(f"/api/visual/jobs/{jid5}", headers=hdr).json()["job"]
            self.assertEqual(j5["status"], "completed", j5.get("error_message"))
            self.created_assets.append(j5["result_summary"]["asset_id"])
            with Image.open(j5["result_summary"]["storage_uri"]) as upscaled:
                self.assertGreater(upscaled.width, 768)


if __name__ == "__main__":
    unittest.main()
