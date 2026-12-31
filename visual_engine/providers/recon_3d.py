"""Local zero-cost Image-to-3D reconstruction provider (Stable Fast 3D + TripoSR fallback)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.providers.base import (
    ProgressCallback,
    ProviderCapability,
    ProviderMetadata,
    Reconstruction3DProvider,
    Reconstruction3DRequest,
    Reconstruction3DResult,
)

_TRIPOSR_SUBPROC_SCRIPT = r"""
import gc
import json
import sys
import types
from pathlib import Path

import mcubes
import numpy as np
import rembg
import torch
from PIL import Image

spec_path = Path(sys.argv[1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

repo_dir = Path(spec["repo_dir"])
ckpt_dir = Path(spec["ckpt_dir"])
image_path = Path(spec["image_path"])
out_dir = Path(spec["output_dir"])
out_dir.mkdir(parents=True, exist_ok=True)
fg_ratio = float(spec.get("foreground_ratio", 0.85))
mc_res = int(spec.get("mc_resolution", 224))
chunk_size = int(spec.get("chunk_size", 8192))
force_cpu = bool(spec.get("force_cpu", False))
run_tag = spec["run_tag"]

# Install pure-PyMCubes drop-in for torchmcubes (matches [z, y, x] return order
# expected by TripoSR's `v_pos = v_pos[..., [2, 1, 0]]` transpose).
if "torchmcubes" not in sys.modules:
    shim = types.ModuleType("torchmcubes")

    def _marching_cubes(level_tensor, threshold=0.0):
        arr = level_tensor.detach().to(torch.float32).cpu().numpy()
        verts, faces = mcubes.marching_cubes(arr, float(threshold))
        verts_zyx = np.ascontiguousarray(verts[:, [2, 1, 0]], dtype=np.float32)
        faces_i64 = np.ascontiguousarray(faces, dtype=np.int64)
        return torch.from_numpy(verts_zyx), torch.from_numpy(faces_i64)

    shim.marching_cubes = _marching_cubes
    sys.modules["torchmcubes"] = shim

sys.path.insert(0, str(repo_dir))
from tsr.system import TSR
from tsr.utils import remove_background, resize_foreground

device = "cuda:0" if torch.cuda.is_available() and not force_cpu else "cpu"
if device.startswith("cuda"):
    torch.cuda.reset_peak_memory_stats()

raw_img = Image.open(image_path)
if raw_img.mode == "RGBA":
    alpha_arr = np.array(raw_img.getchannel("A"))
    has_meaningful_alpha = alpha_arr.min() < 245 and alpha_arr.max() > 10
else:
    has_meaningful_alpha = False

if not has_meaningful_alpha:
    session = rembg.new_session()
    rgba_img = remove_background(raw_img, session)
else:
    rgba_img = raw_img.convert("RGBA")

fg_img = resize_foreground(rgba_img, fg_ratio)
img_np = np.array(fg_img).astype(np.float32) / 255.0
img_np = img_np[:, :, :3] * img_np[:, :, 3:4] + (1.0 - img_np[:, :, 3:4]) * 0.5
cond_img = Image.fromarray((img_np * 255.0).astype(np.uint8))

model = TSR.from_pretrained(
    str(ckpt_dir),
    config_name="config.yaml",
    weight_name="model.ckpt",
)
model.renderer.set_chunk_size(chunk_size)
model.to(device)

with torch.no_grad():
    scene_codes = model([cond_img], device=device)

meshes = model.extract_mesh(scene_codes, has_vertex_color=True, resolution=mc_res)
mesh = meshes[0]
# TripoSR canonical coordinates are right-handed (+X=front/back, +Y=right, +Z=up).
# Permute (x, y, z) -> (y, z, x) (det = +1 proper rotation) so exported GLB
# matches glTF 2.0 (+X=right, +Y=up, +Z=front) and stands upright in Three.js/Blender.
mesh.vertices = np.ascontiguousarray(mesh.vertices[:, [1, 2, 0]], dtype=np.float32)
mesh_path = out_dir / f"triposr_{run_tag}.glb"
mesh.export(str(mesh_path))

vert_count = int(len(mesh.vertices))
face_count = int(len(mesh.faces))
cuda_peak_mb = int(torch.cuda.max_memory_allocated() // (1024 * 1024)) if device.startswith("cuda") else 0

del meshes, scene_codes, model
gc.collect()
if device.startswith("cuda"):
    torch.cuda.empty_cache()

print("TRIPOSR_JSON:" + json.dumps({
    "ok": True,
    "mesh_path": str(mesh_path),
    "model_used": "stabilityai/TripoSR",
    "device": device,
    "cuda_peak_mb": cuda_peak_mb,
    "vertex_count": vert_count,
    "face_count": face_count,
    "mc_resolution": mc_res,
    "has_rigging": False,
    "has_semantic_decomposition": False,
}))
"""

_SF3D_SUBPROC_SCRIPT = r"""
import gc
import json
import sys
from pathlib import Path

import rembg
import torch
from PIL import Image

spec_path = Path(sys.argv[1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))

repo_dir = Path(spec["repo_dir"])
ckpt_dir = Path(spec["ckpt_dir"])
image_path = Path(spec["image_path"])
out_dir = Path(spec["output_dir"])
out_dir.mkdir(parents=True, exist_ok=True)
fg_ratio = float(spec.get("foreground_ratio", 0.85))
tex_res = int(spec.get("texture_resolution", 1024))
run_tag = spec["run_tag"]

sys.path.insert(0, str(repo_dir))
from sf3d.system import SF3D

device = "cuda:0" if torch.cuda.is_available() and not bool(spec.get("force_cpu", False)) else "cpu"
if device.startswith("cuda"):
    torch.cuda.reset_peak_memory_stats()

model = SF3D.from_pretrained(
    str(ckpt_dir),
    config_name="config.yaml",
    weight_name="model.safetensors",
)
model.to(device)
model.eval()

raw_img = Image.open(image_path).convert("RGBA")
mesh, glob_dict = model.run_image([raw_img], bake_resolution=tex_res, remesh="none", vertex_count=-1)
mesh_path = out_dir / f"sf3d_{run_tag}.glb"
mesh.export(str(mesh_path), include_normals=True)
cuda_peak_mb = int(torch.cuda.max_memory_allocated() // (1024 * 1024)) if device.startswith("cuda") else 0

del mesh, model
gc.collect()
if device.startswith("cuda"):
    torch.cuda.empty_cache()

print("SF3D_JSON:" + json.dumps({
    "ok": True,
    "mesh_path": str(mesh_path),
    "model_used": "stabilityai/stable-fast-3d",
    "device": device,
    "cuda_peak_mb": cuda_peak_mb,
    "has_rigging": False,
    "has_semantic_decomposition": False,
}))
"""


class ZeroCost3DReconProvider(Reconstruction3DProvider):
    """Runs Stable Fast 3D when unlocked & compiled, falling back cleanly to TripoSR."""

    def __init__(
        self,
        *,
        python_exe: Path | None = None,
        triposr_dir: Path | None = None,
        sf3d_dir: Path | None = None,
        triposr_repo: Path | None = None,
        sf3d_repo: Path | None = None,
    ):
        cfg = get_config()
        self._explicit_python = python_exe
        self.triposr_dir = (triposr_dir or cfg.triposr_dir).resolve()
        self.sf3d_dir = (sf3d_dir or cfg.sf3d_dir).resolve()
        self.triposr_repo = (triposr_repo or Path(r"D:\PAI_VisualModels\TripoSR_repo")).resolve()
        self.sf3d_repo = (sf3d_repo or Path(r"D:\PAI_VisualModels\SF3D_repo")).resolve()
        self.rembg_dir = (cfg.comfyui_dir / "models" / "rembg").resolve()
        self.metadata = ProviderMetadata(
            provider_id="local_3d_recon",
            display_name="Local 3D Reconstruction (Stable Fast 3D + TripoSR Fallback)",
            runtime="pytorch",
            node_role="secondary",
            capabilities=(ProviderCapability.RECONSTRUCT_3D,),
            vram_req_mb=5200,
            is_paid=False,
            supports_component_decomposition=False,
            supports_auto_rigging=False,
        )
        super().__init__()

    def _python_exe(self) -> Path:
        if self._explicit_python and Path(self._explicit_python).is_file():
            return Path(self._explicit_python)
        cfg = get_config()
        for c in (
            cfg.worker_venv_dir / "Scripts" / "python.exe",
            Path(sys.executable),
        ):
            if c.is_file():
                return c
        return Path(sys.executable)

    def _sf3d_availability(self) -> tuple[bool, str]:
        if not (self.sf3d_repo / "sf3d" / "system.py").is_file():
            return False, "SF3D source repo missing"
        if not (self.sf3d_dir / "model.safetensors").is_file():
            return (
                False,
                "stabilityai/stable-fast-3d weights not downloaded (HuggingFace repo is gated: "
                "accept license at hf.co/stabilityai/stable-fast-3d with HF_TOKEN)",
            )
        py = self._python_exe()
        if not py.is_file():
            return False, "worker_venv python missing"
        try:
            proc = subprocess.run(
                [str(py), "-c", "import texture_baker, uv_unwrapper"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode != 0:
                return False, "SF3D C++ extensions (texture_baker/uv_unwrapper) require MSVC Build Tools"
        except Exception as exc:
            return False, str(exc)
        return True, "ok"

    def _triposr_availability(self) -> tuple[bool, str]:
        if not (self.triposr_repo / "tsr" / "system.py").is_file():
            return False, f"TripoSR repo missing at {self.triposr_repo}"
        if not (self.triposr_dir / "model.ckpt").is_file() or not (self.triposr_dir / "config.yaml").is_file():
            return False, f"TripoSR weights missing at {self.triposr_dir}"
        return True, "ok"

    def health(self) -> dict[str, Any]:
        sf3d_ok, sf3d_reason = self._sf3d_availability()
        tsr_ok, tsr_reason = self._triposr_availability()
        py = self._python_exe()
        cuda_ok = False
        if py.is_file():
            try:
                p = subprocess.run(
                    [str(py), "-c", "import torch, mcubes, trimesh; print(int(torch.cuda.is_available()))"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                cuda_ok = p.returncode == 0 and p.stdout.strip().endswith("1")
            except Exception:
                pass
        return {
            "ok": sf3d_ok or tsr_ok,
            "sf3d_ready": sf3d_ok,
            "sf3d_status": sf3d_reason,
            "triposr_ready": tsr_ok,
            "triposr_status": tsr_reason,
            "cuda_available": cuda_ok,
            "python_exe": str(py),
        }

    def reconstruct(
        self,
        req: Reconstruction3DRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        *,
        mc_resolution: int = 224,
        chunk_size: int = 8192,
        force_cpu: bool = False,
        prefer_triposr: bool = False,
    ) -> Reconstruction3DResult:
        assert_zero_cost(self.metadata.provider_id, None, zero_cost_mode=ZERO_COST_MODE)
        if not req.image_path.is_file():
            raise FileNotFoundError(f"3D input image missing: {req.image_path}")

        output_dir.mkdir(parents=True, exist_ok=True)
        run_tag = uuid.uuid4().hex[:8]
        env = os.environ.copy()
        env["U2NET_HOME"] = str(self.rembg_dir)

        sf3d_ok, sf3d_reason = self._sf3d_availability()
        tsr_ok, tsr_reason = self._triposr_availability()
        py = str(self._python_exe())

        attempted_sf3d_reason = sf3d_reason
        if sf3d_ok and not prefer_triposr:
            if on_progress:
                on_progress(15.0, "sf3d_load", "Running Stable Fast 3D on local GPU")
            spec_p = output_dir / f"sf3d_spec_{run_tag}.json"
            spec_p.write_text(
                json.dumps({
                    "repo_dir": str(self.sf3d_repo),
                    "ckpt_dir": str(self.sf3d_dir),
                    "image_path": str(req.image_path.resolve()),
                    "output_dir": str(output_dir.resolve()),
                    "foreground_ratio": float(req.foreground_ratio),
                    "texture_resolution": int(req.texture_resolution),
                    "force_cpu": bool(force_cpu),
                    "run_tag": run_tag,
                }),
                encoding="utf-8",
            )
            try:
                proc = subprocess.run(
                    [py, "-c", _SF3D_SUBPROC_SCRIPT, str(spec_p)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=300,
                )
            finally:
                spec_p.unlink(missing_ok=True)
            if proc.returncode == 0:
                for line in reversed((proc.stdout or "").splitlines()):
                    if line.startswith("SF3D_JSON:"):
                        data = json.loads(line[len("SF3D_JSON:"):])
                        return Reconstruction3DResult(
                            mesh_path=Path(data["mesh_path"]),
                            model_used=data["model_used"],
                            format="glb",
                            has_rigging=False,
                            has_semantic_decomposition=False,
                            metadata=data,
                        )
            attempted_sf3d_reason = f"SF3D failed: {(proc.stderr or proc.stdout)[-300:]}"
            if not req.fallback_allowed:
                raise RuntimeError(attempted_sf3d_reason)

        if not tsr_ok:
            raise RuntimeError(f"3D reconstruction unavailable: SF3D=({attempted_sf3d_reason}); TripoSR=({tsr_reason})")

        if on_progress:
            on_progress(
                20.0,
                "triposr_infer",
                f"Running local TripoSR reconstruction (SF3D fallback: {attempted_sf3d_reason})",
            )

        spec_p = output_dir / f"tsr_spec_{run_tag}.json"
        spec_p.write_text(
            json.dumps({
                "repo_dir": str(self.triposr_repo),
                "ckpt_dir": str(self.triposr_dir),
                "image_path": str(req.image_path.resolve()),
                "output_dir": str(output_dir.resolve()),
                "foreground_ratio": float(req.foreground_ratio),
                "mc_resolution": int(mc_resolution),
                "chunk_size": int(chunk_size),
                "force_cpu": bool(force_cpu),
                "run_tag": run_tag,
            }),
            encoding="utf-8",
        )
        try:
            proc = subprocess.run(
                [py, "-c", _TRIPOSR_SUBPROC_SCRIPT, str(spec_p)],
                capture_output=True,
                text=True,
                env=env,
                timeout=300,
            )
        finally:
            spec_p.unlink(missing_ok=True)

        if proc.returncode != 0:
            raise RuntimeError(f"TripoSR failed ({proc.returncode}): {proc.stderr or proc.stdout}")

        data = None
        for line in reversed((proc.stdout or "").splitlines()):
            if line.startswith("TRIPOSR_JSON:"):
                data = json.loads(line[len("TRIPOSR_JSON:"):])
                break
        if not data or not data.get("ok"):
            raise RuntimeError(f"TripoSR returned invalid output:\n{proc.stdout}")

        if on_progress:
            on_progress(95.0, "triposr_done", "3D mesh reconstructed via TripoSR")

        return Reconstruction3DResult(
            mesh_path=Path(data["mesh_path"]),
            model_used=str(data.get("model_used") or "stabilityai/TripoSR"),
            format="glb",
            has_rigging=False,
            has_semantic_decomposition=False,
            metadata={
                **data,
                "fallback_reason": attempted_sf3d_reason,
                "decomposition_method": "geometric_connected_islands_only",
            },
        )
