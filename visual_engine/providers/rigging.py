"""Headless Blender Rigify feasibility, genuine armature inspection & honesty guards."""
from __future__ import annotations

import json
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.providers.base import (
    BaseVisualProvider,
    ProgressCallback,
    ProviderCapability,
    ProviderMetadata,
    RigInspectRequest,
    RigInspectResult,
)

_RIG_PROBE_EXPR = (
    "import json, bpy; "
    "bpy.ops.wm.read_factory_settings(use_empty=True); "
    "ok_en = True; "
    "err = ''; "
    "\ntry:\n bpy.ops.preferences.addon_enable(module='rigify')\nexcept Exception as e:\n ok_en = False; err = str(e)\n"
    "print('RIG_PROBE_JSON:' + json.dumps({"
    "'rigify_available': 'rigify' in bpy.context.preferences.addons, "
    "'rigify_generate_op': hasattr(bpy.ops.pose, 'rigify_generate'), "
    "'human_metarig_op': hasattr(bpy.ops.object, 'armature_human_metarig_add'), "
    "'enable_ok': ok_en, 'error': err}))"
)

_BLENDER_RIG_INSPECT_SCRIPT = r"""
import json
import sys
from pathlib import Path

import bpy

argv = sys.argv
spec_path = Path(argv[argv.index("--") + 1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

in_path = Path(spec["mesh_path"])
mode = str(spec.get("mode") or "inspect").lower()
labels = [str(x) for x in (spec.get("anatomical_labels") or [])]

bpy.ops.wm.read_factory_settings(use_empty=True)
rigify_err = ""
try:
    bpy.ops.preferences.addon_enable(module="rigify")
except Exception as exc:
    rigify_err = str(exc)

rigify_available = "rigify" in bpy.context.preferences.addons

ext = in_path.suffix.lower()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=str(in_path))
elif ext in (".glb", ".gltf"):
    bpy.ops.import_scene.gltf(filepath=str(in_path))
elif ext == ".obj":
    bpy.ops.wm.obj_import(filepath=str(in_path))
elif ext == ".stl":
    bpy.ops.wm.stl_import(filepath=str(in_path))
elif ext == ".ply":
    bpy.ops.wm.ply_import(filepath=str(in_path))
else:
    raise RuntimeError(f"Unsupported mesh extension for rig inspection: {ext}")

armatures = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]

bones = []
for arm in armatures:
    mw = arm.matrix_world
    for b in arm.data.bones:
        h = mw @ b.head_local
        t = mw @ b.tail_local
        bones.append({
            "armature": arm.name,
            "name": b.name,
            "parent": b.parent.name if b.parent else None,
            "head": [round(float(h.x), 4), round(float(h.y), 4), round(float(h.z), 4)],
            "tail": [round(float(t.x), 4), round(float(t.y), 4), round(float(t.z), 4)],
            "length": round(float(b.length), 4),
            "connected": bool(b.use_connect),
        })

vgroup_names = []
weighted_verts = 0
total_verts = 0
mesh_layers = []
for m in meshes:
    total_verts += len(m.data.vertices)
    for vg in m.vertex_groups:
        if vg.name not in vgroup_names:
            vgroup_names.append(vg.name)
    for v in m.data.vertices:
        if len(v.groups) > 0:
            weighted_verts += 1
    mesh_layers.append({
        "name": m.name,
        "vertex_count": len(m.data.vertices),
        "face_count": len(m.data.polygons),
        "vertex_groups": [vg.name for vg in m.vertex_groups],
    })

has_armature = len(armatures) > 0
has_rigging = has_armature and len(bones) > 0

anatomical_overlay = {
    "enabled": mode == "anatomical_overlay" or bool(labels),
    "anatomical_clinical_accuracy": False,
    "inspection_only": True,
    "requested_labels": labels,
    "scene_layers": mesh_layers,
    "note": (
        "Visual educational/structural layer overlay only. Never claims medical diagnostic accuracy "
        "or anatomical segmentation from static 3D scans."
    ),
}

print("BLENDER_RIG_JSON:" + json.dumps({
    "ok": True,
    "rigify_available": rigify_available,
    "rigify_error": rigify_err or None,
    "rigify_generate_op": hasattr(bpy.ops.pose, "rigify_generate"),
    "has_armature": has_armature,
    "has_rigging": has_rigging,
    "armature_count": len(armatures),
    "bone_count": len(bones),
    "bones": bones,
    "vertex_group_count": len(vgroup_names),
    "weighted_vertex_count": weighted_verts,
    "total_vertex_count": total_verts,
    "anatomical_overlay": anatomical_overlay,
}))
"""


class BlenderRiggingInspector(BaseVisualProvider):
    """Validates real armatures/bones via Blender Rigify and refuses fake auto-rigging on static scans."""

    def __init__(self, *, blender_exe: Path | None = None, timeout_s: float = 90.0):
        cfg = get_config()
        self.blender_exe = (blender_exe or cfg.blender_exe).expanduser()
        self.timeout_s = float(timeout_s)
        self.metadata = ProviderMetadata(
            provider_id="blender_rigging_inspector",
            display_name="Blender 4.3 Rigify Inspector (Honesty-Gated)",
            runtime="blender",
            node_role="secondary",
            capabilities=(ProviderCapability.RIG_INSPECT,),
            vram_req_mb=0,
            is_paid=False,
            supports_component_decomposition=False,
            supports_auto_rigging=False,  # Static un-jointed TripoSR/SF3D scans are NEVER auto-rigged
        )
        super().__init__()

    def health(self) -> dict[str, Any]:
        exe = self.blender_exe
        if not exe.is_file():
            return {
                "ok": False,
                "blender_exe": str(exe),
                "rigify_available": False,
                "auto_rig_static_scan_supported": False,
                "error": "blender.exe not found",
            }
        try:
            proc = subprocess.run(
                [
                    str(exe),
                    "--background",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "--python-expr",
                    _RIG_PROBE_EXPR,
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            probe: dict[str, Any] = {}
            for line in reversed((proc.stdout or "").splitlines()):
                if line.startswith("RIG_PROBE_JSON:"):
                    probe = json.loads(line[len("RIG_PROBE_JSON:"):])
                    break
            return {
                "ok": proc.returncode == 0 and bool(probe.get("rigify_available")),
                "blender_exe": str(exe),
                "auto_rig_static_scan_supported": False,
                **probe,
            }
        except Exception as exc:
            return {
                "ok": False,
                "blender_exe": str(exe),
                "rigify_available": False,
                "auto_rig_static_scan_supported": False,
                "error": str(exc),
            }

    def inspect(
        self,
        req: RigInspectRequest,
        on_progress: ProgressCallback | None = None,
    ) -> RigInspectResult:
        assert_zero_cost(self.metadata.provider_id, None, zero_cost_mode=ZERO_COST_MODE)
        if not req.mesh_path.is_file():
            raise FileNotFoundError(f"Source mesh file not found: {req.mesh_path}")
        if not self.blender_exe.is_file():
            raise RuntimeError(f"Blender executable missing at {self.blender_exe}")

        if on_progress:
            on_progress(15.0, "blender_rig_inspect", "Inspecting Blender armature, bones & Rigify state")

        tmp_dir = Path(tempfile.mkdtemp(prefix="pai_rig_"))
        run_tag = uuid.uuid4().hex[:8]
        script_path = tmp_dir / f"rig_{run_tag}.py"
        spec_path = tmp_dir / f"rig_spec_{run_tag}.json"
        mode = str(req.mode or "inspect").strip().lower()

        script_path.write_text(_BLENDER_RIG_INSPECT_SCRIPT, encoding="utf-8")
        spec_path.write_text(
            json.dumps({
                "mesh_path": str(req.mesh_path.resolve()),
                "mode": mode,
                "anatomical_labels": list(req.anatomical_labels or []),
            }),
            encoding="utf-8",
        )
        try:
            proc = subprocess.run(
                [
                    str(self.blender_exe),
                    "--background",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(script_path),
                    "--",
                    str(spec_path),
                ],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
        finally:
            script_path.unlink(missing_ok=True)
            spec_path.unlink(missing_ok=True)
            try:
                tmp_dir.rmdir()
            except Exception:
                pass

        if proc.returncode != 0:
            raise RuntimeError(f"Headless Blender rig inspect failed ({proc.returncode}): {proc.stderr or proc.stdout}")

        payload: dict[str, Any] | None = None
        for line in reversed((proc.stdout or "").splitlines()):
            if line.startswith("BLENDER_RIG_JSON:"):
                payload = json.loads(line[len("BLENDER_RIG_JSON:"):])
                break
        if not payload or not payload.get("ok"):
            raise RuntimeError(f"Blender rig inspect did not emit BLENDER_RIG_JSON:\n{proc.stdout}")

        if on_progress:
            on_progress(100.0, "completed", "Blender rig & armature inspection complete")

        has_arm = bool(payload.get("has_armature"))
        has_rig = bool(payload.get("has_rigging"))
        rigify_ok = bool(payload.get("rigify_available"))
        bone_cnt = int(payload.get("bone_count") or 0)

        if mode in ("auto_rig", "auto_rig_static") and not has_rig:
            return RigInspectResult(
                ok=False,
                has_rigging=False,
                has_armature=has_arm,
                rigify_available=rigify_ok,
                armature_count=int(payload.get("armature_count") or 0),
                bone_count=bone_cnt,
                bones=list(payload.get("bones") or []),
                vertex_group_count=int(payload.get("vertex_group_count") or 0),
                anatomical_overlay=dict(payload.get("anatomical_overlay") or {}),
                error_code="UNSUPPORTED_AUTO_RIG_FOR_STATIC_SCAN",
                message=(
                    "Refused fake automatic rigging: static un-jointed 3D scans (TripoSR/SF3D) "
                    "have no skeletal landmarks or skinning weights. Rigify is installed in Blender, "
                    "but P.A.I. never fabricates bones or claims auto-rigging without real rig input."
                ),
                metadata={
                    "weighted_vertex_count": int(payload.get("weighted_vertex_count") or 0),
                    "total_vertex_count": int(payload.get("total_vertex_count") or 0),
                    "rigify_generate_op": bool(payload.get("rigify_generate_op")),
                },
            )

        msg = (
            f"Verified real Blender armature with {bone_cnt} bone(s)."
            if has_rig
            else "Static mesh verified cleanly with zero armatures (`has_rigging=False`)."
        )
        return RigInspectResult(
            ok=True,
            has_rigging=has_rig,
            has_armature=has_arm,
            rigify_available=rigify_ok,
            armature_count=int(payload.get("armature_count") or 0),
            bone_count=bone_cnt,
            bones=list(payload.get("bones") or []),
            vertex_group_count=int(payload.get("vertex_group_count") or 0),
            anatomical_overlay=dict(payload.get("anatomical_overlay") or {}),
            error_code=None,
            message=msg,
            metadata={
                "weighted_vertex_count": int(payload.get("weighted_vertex_count") or 0),
                "total_vertex_count": int(payload.get("total_vertex_count") or 0),
                "rigify_generate_op": bool(payload.get("rigify_generate_op")),
            },
        )
