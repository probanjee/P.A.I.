"""Phase 5 verification suite: Orchestrator, Blender exploded views, Rigify honesty, and Workspace UI."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions.visual_intelligence import visual_intelligence
from core.action_loader import discover_actions
from core.holo_3d_viewer import get_visual_workspace_url
from core.security import SecurityManager
from dashboard.server import DashboardServer
from visual_engine.config import ZERO_COST_MODE, get_config
from visual_engine.db.models import VisualAsset, VisualJob, VisualModelRegistry, VisualNode
from visual_engine.db.session import session_scope
from visual_engine.orchestrator import VisualIntelligenceOrchestrator
from visual_engine.providers.base import MeshProcessRequest, RigInspectRequest
from visual_engine.providers.blender_proc import BlenderMeshProcessor
from visual_engine.providers.rigging import BlenderRiggingInspector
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


def _build_synthetic_test_meshes(blender_exe: Path, out_dir: Path) -> tuple[Path, Path]:
    """Use real headless Blender to emit: (1) static 2-island GLB, (2) genuinely rigged GLB."""
    out_dir.mkdir(parents=True, exist_ok=True)
    static_glb = (out_dir / "two_islands_static.glb").resolve()
    rigged_glb = (out_dir / "two_bone_rigged.glb").resolve()
    script = out_dir / "make_phase5_fixtures.py"
    script.write_text(
        f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.35, location=(-0.6, 0.0, 0.4))
bpy.ops.mesh.primitive_cube_add(size=0.5, location=(0.6, 0.0, 0.4))
bpy.ops.export_scene.gltf(filepath={json.dumps(str(static_glb))}, export_format="GLB", check_existing=False)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.object.armature_add(enter_editmode=True, location=(0.0, 0.0, 0.0))
arm = bpy.context.active_object
arm.name = "PAI_TestArmature"
eb = arm.data.edit_bones
b0 = eb[0]
b0.name = "spine"
b0.head = (0.0, 0.0, 0.0)
b0.tail = (0.0, 0.0, 0.6)
b1 = eb.new("head")
b1.head = (0.0, 0.0, 0.6)
b1.tail = (0.0, 0.0, 1.1)
b1.parent = b0
b1.use_connect = True
bpy.ops.object.mode_set(mode="OBJECT")

bpy.ops.mesh.primitive_cylinder_add(radius=0.2, depth=1.0, location=(0.0, 0.0, 0.5))
mesh_obj = bpy.context.active_object
mesh_obj.name = "PAI_TestRigMesh"
vg0 = mesh_obj.vertex_groups.new(name="spine")
vg1 = mesh_obj.vertex_groups.new(name="head")
for v in mesh_obj.data.vertices:
    if v.co.z <= 0.1:
        vg0.add([v.index], 1.0, "REPLACE")
    else:
        vg1.add([v.index], 1.0, "REPLACE")
mesh_obj.parent = arm
mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
mod.object = arm

bpy.ops.export_scene.gltf(filepath={json.dumps(str(rigged_glb))}, export_format="GLB", export_skins=True, check_existing=False)
""",
        encoding="utf-8",
    )
    try:
        proc = subprocess.run(
            [
                str(blender_exe),
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                str(script),
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Blender fixture build failed: {proc.stderr or proc.stdout}")
    finally:
        script.unlink(missing_ok=True)
    return static_glb, rigged_glb


class TestPhase5HonestyAndBlenderRigging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="pai_phase5_"))
        cls.blender = BlenderMeshProcessor(blender_exe=cls.cfg.blender_exe)
        cls.rig = BlenderRiggingInspector(blender_exe=cls.cfg.blender_exe)
        cls.static_glb, cls.rigged_glb = _build_synthetic_test_meshes(
            cls.cfg.blender_exe, cls.temp_dir / "fixtures"
        )

    def test_rigify_health_static_refusal_exploded_view_and_genuine_rig(self):
        rh = self.rig.health()
        self.assertTrue(rh.get("ok"), f"Blender Rigify probe failed: {rh}")
        self.assertTrue(rh.get("rigify_available"), f"Rigify not available: {rh}")
        self.assertTrue(rh.get("rigify_generate_op"))
        self.assertTrue(rh.get("human_metarig_op"))
        self.assertFalse(rh.get("auto_rig_static_scan_supported"))

        # 1. Static un-jointed multi-island mesh must NEVER fabricate auto-rigging
        ins_static = self.rig.inspect(RigInspectRequest(mesh_path=self.static_glb, mode="inspect"))
        self.assertTrue(ins_static.ok)
        self.assertFalse(ins_static.has_rigging)
        self.assertFalse(ins_static.has_armature)
        self.assertEqual(ins_static.bone_count, 0)

        refused = self.rig.inspect(RigInspectRequest(mesh_path=self.static_glb, mode="auto_rig_static"))
        self.assertFalse(refused.ok)
        self.assertFalse(refused.has_rigging)
        self.assertEqual(refused.error_code, "UNSUPPORTED_AUTO_RIG_FOR_STATIC_SCAN")

        anat = self.rig.inspect(
            RigInspectRequest(
                mesh_path=self.static_glb,
                mode="anatomical_overlay",
                anatomical_labels=["sphere_part", "cube_part"],
            )
        )
        self.assertTrue(anat.ok)
        self.assertFalse(anat.anatomical_overlay.get("anatomical_clinical_accuracy", True))
        self.assertTrue(anat.anatomical_overlay.get("inspection_only"))

        # 2. Exploded-view generation via headless Blender
        exp_out = self.temp_dir / "exploded"
        exp_res = self.blender.process(
            MeshProcessRequest(
                mesh_path=self.static_glb,
                operations=["validate", "normalize", "separate_islands", "explode_islands"],
                export_formats=["glb", "obj", "stl"],
                explode_factor=1.0,
            ),
            exp_out,
        )
        self.assertTrue(exp_res.validation.get("exploded_applied"))
        self.assertEqual(exp_res.validation.get("connected_islands"), 2)
        self.assertFalse(exp_res.is_rigged)
        self.assertEqual(exp_res.decomposition_method, "geometric_connected_islands_only")
        for fmt in ("glb", "obj", "stl"):
            self.assertTrue(exp_res.output_paths[fmt].is_file())

        # 3. Genuine rigged GLB must report real bones and parent hierarchy
        ins_rigged = self.rig.inspect(RigInspectRequest(mesh_path=self.rigged_glb, mode="validate_rig"))
        self.assertTrue(ins_rigged.ok)
        self.assertTrue(ins_rigged.has_rigging)
        self.assertTrue(ins_rigged.has_armature)
        self.assertGreaterEqual(ins_rigged.bone_count, 2)
        bone_names = {b["name"]: b["parent"] for b in ins_rigged.bones}
        self.assertIn("spine", bone_names)
        self.assertIn("head", bone_names)
        self.assertEqual(bone_names["head"], "spine")
        self.assertGreaterEqual(ins_rigged.vertex_group_count, 2)
        print("PHASE5_BLENDER_RIG_METRICS:", "rigify=", rh.get("rigify_available"), "bones=", bone_names)


class TestPhase5OrchestratorSecurityAndWorkspace(unittest.TestCase):
    def test_zero_cost_action_discovery_workspace_and_biometric_gates(self):
        self.assertTrue(ZERO_COST_MODE)
        self.assertTrue(get_visual_workspace_url().endswith("/visual"))

        acts = discover_actions(_PAI_DIR / "actions")
        self.assertTrue(acts.has("visual_intelligence"))
        self.assertTrue(acts.has("holo_studio"))

        sec = SecurityManager()
        sec.mode = "normal"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # Paid cloud API mentions must be strictly blocked by ZERO_COST_MODE
        r_paid = tc.post(
            "/api/visual/orchestrate",
            headers=hdr,
            json={"request": "Use DALL-E or FLUX.2 [pro] API to generate a sports car"},
        )
        self.assertEqual(r_paid.status_code, 403)

        # Normal user cannot run Creator-gated 3D/explode/rig orchestrations
        r_3d = tc.post(
            "/api/visual/orchestrate",
            headers=hdr,
            json={"request": "Convert this photo into a 3D GLB model", "source_asset_id": "dummy"},
        )
        self.assertEqual(r_3d.status_code, 403)

        r_rig = tc.post(
            "/api/visual/3d/rig-inspect",
            headers=hdr,
            json={"source_asset_id": "dummy", "mode": "inspect"},
        )
        self.assertEqual(r_rig.status_code, 403)

        # Direct explicit procedural wireframe remains strictly opt-in
        r_proc = tc.post(
            "/api/visual/orchestrate",
            headers=hdr,
            json={"request": "Draw a procedural wireframe technical hologram schematic"},
        )
        self.assertEqual(r_proc.status_code, 200)
        self.assertEqual(r_proc.json()["plan"]["task_type"], "procedural_tech")

        # Verify Phase 5 Visual Workspace HTML & JS remain 100% offline zero-CDN
        html_res = tc.get("/visual")
        js_res = tc.get("/visual-static/workspace.js")
        self.assertEqual(html_res.status_code, 200)
        self.assertEqual(js_res.status_code, 200)
        self.assertNotIn("https://", html_res.text.lower())
        self.assertNotIn("https://", js_res.text.lower())
        for cid in ("orchInput", "orchBtn", "maskCanvas", "inpaintBtn", "promptSegmentBtn", "explodeSlider", "rigInspectBtn", "testAutoRigBtn", "jobList"):
            self.assertIn(cid, html_res.text)
            self.assertIn(cid, js_res.text)


class TestPhase5LiveGpuOrchestrationPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = get_config()
        cls.worker = PrimaryImageWorker(allow_local_vision_fallback=True)
        cls.rig = BlenderRiggingInspector(blender_exe=cls.cfg.blender_exe)
        cls.created_jobs: list[str] = []
        cls.created_assets: list[str] = []
        cls.created_nodes: list[str] = []
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="pai_p5_live_"))

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("PAI_KEEP_PHASE5_TEST_ARTIFACTS") == "1":
            return
        from sqlalchemy import select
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

    def test_end_to_end_orchestrate_explode_and_rig_honesty(self):
        self.assertTrue(self.worker.ensure_comfyui_running(timeout_s=45.0))
        self.assertTrue(self.rig.health().get("rigify_available"))

        sec = SecurityManager()
        sec.mode = "creator"
        dash = DashboardServer(security_manager=sec)
        key = dash.new_key()
        tc = TestClient(dash.app)
        tok = tc.post("/login", json={"pin": key}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Natural-language orchestrate -> real ComfyUI SDXL generation
        o1 = tc.post(
            "/api/visual/orchestrate",
            headers=hdr,
            json={
                "request": "Generate a clean studio photo of a dark green ceramic teapot isolated on white background",
                "style_intent": "product",
                "use_ollama": True,
            },
        )
        self.assertEqual(o1.status_code, 200, o1.text)
        jid1 = o1.json()["job"]["id"]
        self.created_jobs.append(jid1)
        self.assertTrue(self.worker.poll_once())
        j1 = tc.get(f"/api/visual/jobs/{jid1}", headers=hdr).json()["job"]
        self.assertEqual(j1["status"], "completed", j1.get("error_message"))
        aid_img = j1["result_summary"]["asset_id"]
        self.created_assets.append(aid_img)

        # 2. Natural-language orchestrate -> real TripoSR 3D GLB + Blender validation
        o2 = tc.post(
            "/api/visual/orchestrate",
            headers=hdr,
            json={
                "request": "Convert this teapot image into a 3D GLB model",
                "source_asset_id": aid_img,
                "export_formats": ["glb"],
            },
        )
        self.assertEqual(o2.status_code, 200, o2.text)
        self.assertEqual(o2.json()["plan"]["task_type"], "reconstruct_3d")
        jid2 = o2.json()["job"]["id"]
        self.created_jobs.append(jid2)
        self.assertTrue(self.worker.poll_once())
        j2 = tc.get(f"/api/visual/jobs/{jid2}", headers=hdr).json()["job"]
        self.assertEqual(j2["status"], "completed", j2.get("error_message"))
        for info in (j2["result_summary"].get("exports") or {}).values():
            self.created_assets.append(info["id"])
        aid_glb = j2["result_summary"]["asset_id"]

        # 3. Blender Exploded-View endpoint
        e_resp = tc.post(
            "/api/visual/3d/explode",
            headers=hdr,
            json={
                "source_asset_id": aid_glb,
                "explode_factor": 0.9,
                "export_formats": ["glb", "obj", "stl"],
            },
        )
        self.assertEqual(e_resp.status_code, 200)
        jid3 = e_resp.json()["job"]["id"]
        self.created_jobs.append(jid3)
        self.assertTrue(self.worker.poll_once())
        j3 = tc.get(f"/api/visual/jobs/{jid3}", headers=hdr).json()["job"]
        self.assertEqual(j3["status"], "completed", j3.get("error_message"))
        for info in (j3["result_summary"].get("exports") or {}).values():
            self.created_assets.append(info["id"])
        self.assertEqual(j3["result_summary"]["explode_factor"], 0.9)
        self.assertFalse(j3["result_summary"]["has_rigging"])
        self.assertFalse(j3["result_summary"]["has_semantic_decomposition"])

        # 4. Honest Rigify inspect on Primary -> SecondaryWorkerClient static auto-rig refusal
        ri_resp = tc.post(
            "/api/visual/3d/rig-inspect",
            headers=hdr,
            json={"source_asset_id": aid_glb, "mode": "inspect"},
        )
        self.assertEqual(ri_resp.status_code, 200)
        jid4 = ri_resp.json()["job"]["id"]
        self.created_jobs.append(jid4)
        self.assertTrue(self.worker.poll_once())
        j4 = tc.get(f"/api/visual/jobs/{jid4}", headers=hdr).json()["job"]
        self.assertEqual(j4["status"], "completed", j4.get("error_message"))
        self.assertFalse(j4["result_summary"]["has_rigging"])
        self.assertTrue(j4["result_summary"]["rigify_available"])
        self.assertEqual(j4["result_summary"]["bone_count"], 0)

        sec_nid = f"lenovo-rig-sim-{uuid.uuid4().hex[:6]}"
        self.created_nodes.append(sec_nid)
        sec_worker = SecondaryWorkerClient(
            node_id=sec_nid,
            primary_url="http://127.0.0.1:8000",
            capabilities=("mesh_proc",),
            work_dir=self.temp_dir / "sec_rig_cache",
            http_client=_TestClientHttpAdapter(tc),
            register_default_handlers=True,
        )
        self.assertTrue(sec_worker.register_once()["ok"])
        try:
            ref_resp = tc.post(
                "/api/visual/3d/rig-inspect",
                headers=hdr,
                json={"source_asset_id": aid_glb, "mode": "auto_rig_static", "target_node_id": sec_nid},
            )
            self.assertEqual(ref_resp.status_code, 200)
            jid5 = ref_resp.json()["job"]["id"]
            self.created_jobs.append(jid5)
            self.assertTrue(sec_worker.poll_and_execute_once())
            j5 = tc.get(f"/api/visual/jobs/{jid5}", headers=hdr).json()["job"]
            self.assertEqual(j5["status"], "failed")
            self.assertEqual(j5["error_code"], "UNSUPPORTED_AUTO_RIG_FOR_STATIC_SCAN")
        finally:
            sec_worker.stop()
            with session_scope(self.cfg.postgres_url) as db:
                n = db.get(VisualNode, sec_nid)
                if n is not None:
                    n.status = "offline"

        # 5. Direct voice/chat action tool invocation ('visual_intelligence')
        before_ids = {j["id"] for j in self.worker.broker.list_jobs(limit=10)}
        out_txt = visual_intelligence(
            parameters={"request": "Inspect the rig on my teapot 3D model", "source_asset_id": aid_glb},
            security_manager=sec,
        )
        for j in self.worker.broker.list_jobs(limit=10):
            if j["id"] not in before_ids:
                self.created_jobs.append(j["id"])
        self.assertIn("has_rigging=False", out_txt)
        print(
            "PHASE5_LIVE_METRICS:",
            f"sdxl_vram={j1['result_summary'].get('vram_peak_mb')}MB",
            f"triposr_vram={j2['result_summary'].get('vram_peak_mb')}MB",
            f"explode_factor={j3['result_summary'].get('explode_factor')}",
            f"tool_out={out_txt}",
        )


if __name__ == "__main__":
    unittest.main()
