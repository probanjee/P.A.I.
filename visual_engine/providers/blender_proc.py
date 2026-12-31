"""Sandboxed headless Blender mesh validation, island inspection, and GLB/OBJ/STL exporter."""
from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Any

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.providers.base import (
    MeshProcessRequest,
    MeshProcessResult,
    MeshProcessorProvider,
    ProgressCallback,
    ProviderCapability,
    ProviderMetadata,
)

_BLENDER_WORKER_SCRIPT = r"""
import json
import math
import subprocess
import uuid
from collections import deque
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

argv = sys.argv
spec_path = Path(argv[argv.index("--") + 1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

in_path = Path(spec["mesh_path"])
out_dir = Path(spec["output_dir"])
out_dir.mkdir(parents=True, exist_ok=True)
ops = [str(x).lower() for x in (spec.get("operations") or [])]
export_formats = [str(x).lower().lstrip(".") for x in (spec.get("export_formats") or ["glb"])]
target_faces = spec.get("target_faces")
explode_factor = float(spec.get("explode_factor") or 0.0)
run_tag = spec["run_tag"]

bpy.ops.wm.read_factory_settings(use_empty=True)

ext = in_path.suffix.lower()
if ext in (".glb", ".gltf"):
    bpy.ops.import_scene.gltf(filepath=str(in_path))
elif ext == ".obj":
    bpy.ops.wm.obj_import(filepath=str(in_path))
elif ext == ".stl":
    bpy.ops.wm.stl_import(filepath=str(in_path))
elif ext == ".ply":
    bpy.ops.wm.ply_import(filepath=str(in_path))
else:
    raise RuntimeError(f"Unsupported mesh input extension: {ext}")

mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if not mesh_objs:
    raise RuntimeError(f"No mesh geometry found in {in_path}")

# Re-weld split corner vertices created by glTF vertex-attribute export so decimation,
# manifold/island topology checks, and LOOSE separation operate on shared topological edges.
for o in mesh_objs:
    if len(o.data.vertices) > 0 and len(o.data.polygons) > 0:
        bm_w = bmesh.new()
        bm_w.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm_w, verts=bm_w.verts, dist=1e-6)
        bm_w.normal_update()
        bm_w.to_mesh(o.data)
        bm_w.free()
        o.data.update()

def _count_islands(bm):
    visited = set()
    islands = 0
    bm.verts.ensure_lookup_table()
    for v in bm.verts:
        if v.index in visited:
            continue
        islands += 1
        q = deque([v])
        visited.add(v.index)
        while q:
            cur = q.popleft()
            for e in cur.link_edges:
                other = e.other_vert(cur)
                if other.index not in visited:
                    visited.add(other.index)
                    q.append(other)
    return islands

# Optional geometric normalization & decimation
if "normalize" in ops:
    min_co = Vector((float("inf"), float("inf"), float("inf")))
    max_co = Vector((float("-inf"), float("-inf"), float("-inf")))
    for o in mesh_objs:
        mw = o.matrix_world
        for corner in o.bound_box:
            wc = mw @ Vector(corner)
            min_co.x = min(min_co.x, wc.x)
            min_co.y = min(min_co.y, wc.y)
            min_co.z = min(min_co.z, wc.z)
            max_co.x = max(max_co.x, wc.x)
            max_co.y = max(max_co.y, wc.y)
            max_co.z = max(max_co.z, wc.z)
    cx = 0.5 * (min_co.x + max_co.x)
    cy = 0.5 * (min_co.y + max_co.y)
    cz = min_co.z
    extent = max(max_co.x - min_co.x, max_co.y - min_co.y, max_co.z - min_co.z, 1e-5)
    scale = (1.0 / extent) if extent > 10.0 or extent < 0.05 else 1.0
    for o in mesh_objs:
        o.location.x -= cx
        o.location.y -= cy
        o.location.z -= cz
        if scale != 1.0:
            o.scale *= scale
    bpy.context.view_layer.update()

if target_faces and int(target_faces) > 0:
    total_polys = sum(len(o.data.polygons) for o in mesh_objs)
    if total_polys > int(target_faces):
        ratio = max(0.05, min(1.0, float(target_faces) / float(total_polys)))
        for o in mesh_objs:
            bpy.context.view_layer.objects.active = o
            mod = o.modifiers.new(name="PAI_Decimate", type="DECIMATE")
            mod.ratio = ratio
            bpy.ops.object.modifier_apply(modifier=mod.name)

if "separate_islands" in ops or "explode_islands" in ops or explode_factor > 0.0:
    for o in list(mesh_objs):
        bm_chk = bmesh.new()
        bm_chk.from_mesh(o.data)
        isl_cnt = _count_islands(bm_chk)
        bm_chk.free()
        if 1 < isl_cnt <= 24:
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            bpy.context.view_layer.objects.active = o
            try:
                bpy.ops.mesh.separate(type="LOOSE")
            except Exception:
                pass
    mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and len(o.data.polygons) > 0]

explode_offsets = {}
exploded_applied = False
if ("explode_islands" in ops or explode_factor > 0.0) and explode_factor > 0.0 and len(mesh_objs) > 1:
    centers = []
    for o in mesh_objs:
        mw = o.matrix_world
        pts = [mw @ Vector(c) for c in o.bound_box]
        oc = sum(pts, Vector((0.0, 0.0, 0.0))) / max(1, len(pts))
        centers.append(oc)
    global_center = sum(centers, Vector((0.0, 0.0, 0.0))) / max(1, len(centers))
    for idx, (o, oc) in enumerate(zip(mesh_objs, centers)):
        delta = oc - global_center
        if delta.length < 1e-5:
            ang = idx * 2.399963229728653
            delta = Vector((math.cos(ang), math.sin(ang), 0.35))
        shift = delta.normalized() * (0.45 * explode_factor)
        o.location += shift
        explode_offsets[o.name] = [round(float(shift.x), 4), round(float(shift.y), 4), round(float(shift.z), 4)]
    bpy.context.view_layer.update()
    exploded_applied = True

# Ensure imported vertex-color GLBs (e.g. TripoSR) get a real PBR Principled BSDF material
# referencing COLOR_0 so glTF exports carry visible base color shaders into Three.js.
_vcol_mats = {}
for o in mesh_objs:
    if not o.data.materials and len(o.data.color_attributes) > 0:
        cname = o.data.color_attributes[0].name
        mat = _vcol_mats.get(cname)
        if mat is None:
            mat = bpy.data.materials.new(name=f"PAI_VertexColor_PBR_{cname}")
            mat.use_nodes = True
            nt = mat.node_tree
            bsdf = nt.nodes.get("Principled BSDF")
            if bsdf is not None:
                vc = nt.nodes.new("ShaderNodeVertexColor")
                vc.layer_name = cname
                nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
                if "Roughness" in bsdf.inputs:
                    bsdf.inputs["Roughness"].default_value = 0.55
            _vcol_mats[cname] = mat
        o.data.materials.append(mat)

# Inspect geometry across all scene mesh objects
total_verts = 0
total_edges = 0
total_faces = 0
total_tris = 0
non_manifold_edges = 0
boundary_edges = 0
loose_verts = 0
degenerate_faces = 0
total_islands = 0
hierarchy = []

world_min = Vector((float("inf"), float("inf"), float("inf")))
world_max = Vector((float("-inf"), float("-inf"), float("-inf")))

depsgraph = bpy.context.evaluated_depsgraph_get()
for idx, o in enumerate(mesh_objs):
    bm = bmesh.new()
    bm.from_object(o, depsgraph)
    bm.normal_update()
    vc = len(bm.verts)
    ec = len(bm.edges)
    fc = len(bm.faces)
    tc = sum(max(1, len(f.verts) - 2) for f in bm.faces)
    nme = sum(1 for e in bm.edges if not e.is_manifold)
    be = sum(1 for e in bm.edges if e.is_boundary)
    lv = sum(1 for v in bm.verts if len(v.link_edges) == 0)
    df = sum(1 for f in bm.faces if f.calc_area() <= 1e-10)
    isl = _count_islands(bm)
    bm.free()

    total_verts += vc
    total_edges += ec
    total_faces += fc
    total_tris += tc
    non_manifold_edges += nme
    boundary_edges += be
    loose_verts += lv
    degenerate_faces += df
    total_islands += isl

    mw = o.matrix_world
    omin = Vector((float("inf"), float("inf"), float("inf")))
    omax = Vector((float("-inf"), float("-inf"), float("-inf")))
    for corner in o.bound_box:
        wc = mw @ Vector(corner)
        for ax in range(3):
            omin[ax] = min(omin[ax], wc[ax])
            omax[ax] = max(omax[ax], wc[ax])
            world_min[ax] = min(world_min[ax], wc[ax])
            world_max[ax] = max(world_max[ax], wc[ax])

    hierarchy.append({
        "name": o.name,
        "type": "MESH",
        "parent": o.parent.name if o.parent else None,
        "index": idx,
        "vertex_count": vc,
        "face_count": fc,
        "triangle_count": tc,
        "connected_islands": isl,
        "explode_offset_m": explode_offsets.get(o.name, [0.0, 0.0, 0.0]),
        "bbox_dimensions_m": [
            round(float(omax.x - omin.x), 4),
            round(float(omax.y - omin.y), 4),
            round(float(omax.z - omin.z), 4),
        ],
        "decomposition_scope": "geometric_connected_islands_only",
    })

output_paths = {}
for fmt in export_formats:
    out_file = out_dir / f"processed_{run_tag}.{fmt}"
    if fmt == "glb":
        bpy.ops.export_scene.gltf(
            filepath=str(out_file),
            export_format="GLB",
            export_materials="EXPORT",
            export_attributes=True,
            check_existing=False,
        )
    elif fmt == "obj":
        if hasattr(bpy.ops.wm, "obj_export"):
            bpy.ops.wm.obj_export(filepath=str(out_file), export_materials=True)
        else:
            bpy.ops.export_scene.obj(filepath=str(out_file), use_materials=True)
    elif fmt == "stl":
        if hasattr(bpy.ops.wm, "stl_export"):
            bpy.ops.wm.stl_export(filepath=str(out_file))
        else:
            bpy.ops.export_mesh.stl(filepath=str(out_file))
    else:
        continue
    if out_file.is_file():
        output_paths[fmt] = str(out_file)

armatures = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
bones = []
for arm in armatures:
    for b in arm.data.bones:
        bones.append({
            "armature": arm.name,
            "name": b.name,
            "parent": b.parent.name if b.parent else None,
            "length": round(float(b.length), 4),
        })

validation = {
    "valid": total_verts > 0 and total_faces > 0,
    "mesh_object_count": len(mesh_objs),
    "vertex_count": total_verts,
    "edge_count": total_edges,
    "face_count": total_faces,
    "triangle_count": total_tris,
    "connected_islands": total_islands,
    "non_manifold_edges": non_manifold_edges,
    "boundary_edges": boundary_edges,
    "loose_vertices": loose_verts,
    "degenerate_faces": degenerate_faces,
    "watertight": bool(total_faces > 0 and non_manifold_edges == 0 and boundary_edges == 0),
    "has_armature": len(armatures) > 0,
    "bone_count": len(bones),
    "explode_factor": round(float(explode_factor), 4),
    "exploded_applied": exploded_applied,
    "bbox_min_m": [round(float(world_min.x), 4), round(float(world_min.y), 4), round(float(world_min.z), 4)],
    "bbox_max_m": [round(float(world_max.x), 4), round(float(world_max.y), 4), round(float(world_max.z), 4)],
    "dimensions_m": [
        round(float(world_max.x - world_min.x), 4),
        round(float(world_max.y - world_min.y), 4),
        round(float(world_max.z - world_min.z), 4),
    ],
}

print("BLENDER_JSON:" + json.dumps({
    "ok": True,
    "output_paths": output_paths,
    "hierarchy": hierarchy,
    "validation": validation,
    "bones": bones,
    "is_rigged": bool(len(armatures) > 0 and len(bones) > 0),
    "decomposition_method": "geometric_connected_islands_only",
}))
"""


class BlenderMeshProcessor(MeshProcessorProvider):
    """Executes headless Blender validation, normalization, island inspection & export."""

    def __init__(self, *, blender_exe: Path | None = None, timeout_s: float = 180.0):
        cfg = get_config()
        self.blender_exe = (blender_exe or cfg.blender_exe).expanduser()
        self.timeout_s = float(timeout_s)
        self.metadata = ProviderMetadata(
            provider_id="blender_headless",
            display_name="Blender 4.3 Headless Mesh Processor",
            runtime="blender",
            node_role="secondary",
            capabilities=(ProviderCapability.MESH_PROCESS,),
            vram_req_mb=0,
            is_paid=False,
            supports_component_decomposition=False,  # Geometric connected islands only
            supports_auto_rigging=False,
        )
        super().__init__()

    def health(self) -> dict[str, Any]:
        exe = self.blender_exe
        if not exe.is_file():
            return {"ok": False, "blender_exe": str(exe), "error": "blender.exe not found"}
        try:
            proc = subprocess.run(
                [str(exe), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            line = (proc.stdout or "").splitlines()[0] if proc.stdout else ""
            return {"ok": proc.returncode == 0, "blender_exe": str(exe), "version": line.strip()}
        except Exception as exc:
            return {"ok": False, "blender_exe": str(exe), "error": str(exc)}

    def process(
        self,
        req: MeshProcessRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> MeshProcessResult:
        assert_zero_cost(self.metadata.provider_id, None, zero_cost_mode=ZERO_COST_MODE)
        if not req.mesh_path.is_file():
            raise FileNotFoundError(f"Source mesh file not found: {req.mesh_path}")
        if not self.blender_exe.is_file():
            raise RuntimeError(f"Blender executable missing at {self.blender_exe}")

        output_dir.mkdir(parents=True, exist_ok=True)
        run_tag = uuid.uuid4().hex[:8]
        script_path = output_dir / f"blender_job_{run_tag}.py"
        spec_path = output_dir / f"blender_spec_{run_tag}.json"

        script_path.write_text(_BLENDER_WORKER_SCRIPT, encoding="utf-8")
        spec_path.write_text(
            json.dumps({
                "mesh_path": str(req.mesh_path.resolve()),
                "output_dir": str(output_dir.resolve()),
                "operations": list(req.operations or []),
                "export_formats": list(req.export_formats or ["glb"]),
                "target_faces": req.target_faces,
                "explode_factor": float(getattr(req, "explode_factor", 0.0) or 0.0),
                "run_tag": run_tag,
            }),
            encoding="utf-8",
        )

        if on_progress:
            on_progress(15.0, "blender_start", "Running sandboxed headless Blender mesh pipeline")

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

        if proc.returncode != 0:
            raise RuntimeError(f"Headless Blender failed ({proc.returncode}): {proc.stderr or proc.stdout}")

        payload = None
        for line in reversed((proc.stdout or "").splitlines()):
            if line.startswith("BLENDER_JSON:"):
                payload = json.loads(line[len("BLENDER_JSON:"):])
                break
        if not payload or not payload.get("ok"):
            raise RuntimeError(f"Blender did not return BLENDER_JSON result:\n{proc.stdout}")

        if on_progress:
            on_progress(100.0, "completed", "Blender mesh validation & export complete")

        out_paths = {k: Path(v) for k, v in (payload.get("output_paths") or {}).items()}
        val = dict(payload.get("validation") or {})
        return MeshProcessResult(
            output_paths=out_paths,
            hierarchy=list(payload.get("hierarchy") or []),
            validation=val,
            is_rigged=bool(payload.get("is_rigged", False)),
            decomposition_method=str(payload.get("decomposition_method") or "geometric_connected_islands_only"),
            bones=list(payload.get("bones") or []),
            metadata={"explode_factor": val.get("explode_factor", 0.0), "exploded_applied": val.get("exploded_applied", False)},
        )
