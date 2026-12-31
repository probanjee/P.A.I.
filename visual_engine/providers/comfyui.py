"""Local ComfyUI + rembg image generation, editing, inpainting & upscaling provider."""
from __future__ import annotations

import json
import random
import subprocess
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable

import requests
from PIL import Image
from websockets.sync.client import connect as ws_connect

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.providers.base import (
    AssetArtifact,
    ImageGenProvider,
    ImageGenRequest,
    ProgressCallback,
    ProviderCapability,
    ProviderMetadata,
)


def _snap_dim(val: int, lo: int = 256, hi: int = 1536) -> int:
    v = max(lo, min(hi, int(val)))
    return max(lo, (v // 8) * 8)


class ComfyUIImageProvider(ImageGenProvider):
    """Drives local ComfyUI over HTTP + WebSocket (127.0.0.1:8188, zero-cost)."""

    def __init__(self, base_url: str | None = None, comfyui_dir: Path | None = None):
        cfg = get_config()
        self.base_url = (base_url or cfg.comfyui_url).rstrip("/")
        self.comfyui_dir = (comfyui_dir or cfg.comfyui_dir).resolve()
        self.metadata = ProviderMetadata(
            provider_id="comfyui_local",
            display_name="ComfyUI Local (SDXL 1.0 / SD 1.5 / FLUX Q4)",
            runtime="comfyui",
            node_role="primary",
            capabilities=(
                ProviderCapability.TEXT_TO_IMAGE,
                ProviderCapability.IMAGE_TO_IMAGE,
                ProviderCapability.INPAINT,
                ProviderCapability.OUTPAINT,
                ProviderCapability.BG_REMOVE,
                ProviderCapability.UPSCALE,
            ),
            vram_req_mb=5800,
            endpoint_url=self.base_url,
            is_paid=False,
        )
        super().__init__()
        self._session = requests.Session()

    def health(self) -> dict:
        try:
            r = self._session.get(f"{self.base_url}/api/system_stats", timeout=3.0)
            if r.status_code == 404:
                r = self._session.get(f"{self.base_url}/system_stats", timeout=3.0)
            r.raise_for_status()
            stats = r.json()
            ckpts = self.list_checkpoints()
            vaes = self.list_vaes()
            upscalers = self.list_upscalers()
            return {
                "ok": True,
                "url": self.base_url,
                "system_stats": stats,
                "checkpoints": ckpts,
                "vaes": vaes,
                "upscale_models": upscalers,
            }
        except Exception as exc:
            return {"ok": False, "url": self.base_url, "error": str(exc)}

    def _object_choices(self, node_name: str, input_key: str) -> list[str]:
        try:
            r = self._session.get(f"{self.base_url}/object_info/{node_name}", timeout=5.0)
            r.raise_for_status()
            data = r.json()
            inp = (
                data.get(node_name, {})
                .get("input", {})
                .get("required", {})
                .get(input_key)
            )
            if isinstance(inp, list) and inp:
                if isinstance(inp[0], list):
                    return [str(x) for x in inp[0]]
                if inp[0] == "COMBO" and len(inp) > 1 and isinstance(inp[1], dict):
                    opts = inp[1].get("options")
                    if isinstance(opts, list):
                        return [str(x) for x in opts]
        except Exception:
            pass
        return []

    def list_checkpoints(self) -> list[str]:
        return self._object_choices("CheckpointLoaderSimple", "ckpt_name")

    def list_vaes(self) -> list[str]:
        return self._object_choices("VAELoader", "vae_name")

    def list_upscalers(self) -> list[str]:
        return self._object_choices("UpscaleModelLoader", "model_name")

    def select_checkpoint(self, requested: str | None = None, *, low_vram: bool = False) -> str:
        installed = self.list_checkpoints()
        if not installed:
            raise RuntimeError(
                f"No checkpoints found in ComfyUI ({self.comfyui_dir / 'models' / 'checkpoints'})."
            )
        if requested:
            for ck in installed:
                if ck.lower() == requested.lower() or requested.lower() in ck.lower():
                    return ck

        if low_vram:
            for ck in installed:
                if any(t in ck.lower() for t in ("v1-5", "sd15", "sd_1.5", "inpaint")):
                    return ck

        for ck in installed:
            if "xl" in ck.lower() and "inpaint" not in ck.lower():
                return ck
        return installed[0]

    def select_vae(self, ckpt_name: str) -> str | None:
        vaes = self.list_vaes()
        if "xl" in ckpt_name.lower():
            for v in vaes:
                if "sdxl" in v.lower():
                    return v
        return None

    def unload_models(self) -> None:
        """Ask ComfyUI to evict all cached weights from VRAM & free memory."""
        try:
            self._session.post(
                f"{self.base_url}/free",
                json={"unload_models": True, "free_memory": True},
                timeout=10.0,
            )
        except Exception:
            pass

    def interrupt(self) -> None:
        try:
            self._session.post(f"{self.base_url}/interrupt", timeout=3.0)
        except Exception:
            pass

    def _upload_image(self, path: Path, prefix: str = "pai_in") -> str:
        if not path.is_file():
            raise FileNotFoundError(f"Source image does not exist: {path}")
        with path.open("rb") as f:
            resp = self._session.post(
                f"{self.base_url}/upload/image",
                files={"image": (f"{prefix}_{path.name}", f, "image/png")},
                data={"overwrite": "true"},
                timeout=30.0,
            )
        resp.raise_for_status()
        info = resp.json()
        return str(info.get("name") or f"{prefix}_{path.name}")

    def _ws_url(self, client_id: str) -> str:
        parsed = urllib.parse.urlparse(self.base_url)
        ws_scheme = "wss" if parsed.scheme == "https" else "ws"
        return f"{ws_scheme}://{parsed.netloc}/ws?clientId={urllib.parse.quote(client_id)}"

    def _build_workflow(self, req: ImageGenRequest, *, low_vram: bool = False) -> tuple[dict[str, Any], str]:
        mode = (req.mode or "text_to_image").strip().lower()
        seed = req.seed if req.seed is not None else random.randint(1, 2**31 - 1)

        if mode == "upscale":
            if not req.source_image:
                raise ValueError("upscale requires source_image.")
            up_models = self.list_upscalers()
            if not up_models:
                raise RuntimeError(f"No upscale models found in {self.comfyui_dir / 'models' / 'upscale_models'}.")
            up_name = up_models[0]
            for m in up_models:
                if "realesrgan" in m.lower():
                    up_name = m
                    break
            img_name = self._upload_image(req.source_image, prefix="up")
            wf = {
                "1": {"class_type": "LoadImage", "inputs": {"image": img_name}},
                "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": up_name}},
                "3": {
                    "class_type": "ImageUpscaleWithModel",
                    "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]},
                },
                "4": {
                    "class_type": "SaveImage",
                    "inputs": {"filename_prefix": "pai_upscale", "images": ["3", 0]},
                },
            }
            return wf, up_name

        ckpt = self.select_checkpoint(req.model_name, low_vram=low_vram)
        vae_name = self.select_vae(ckpt)
        steps = max(4, min(60, int(req.steps)))
        cfg = max(1.0, min(15.0, float(req.cfg_scale)))

        wf: dict[str, Any] = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        }
        if vae_name:
            wf["2"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}}
            vae_ref = ["2", 0]
        else:
            vae_ref = ["1", 2]

        wf["3"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": req.prompt or "", "clip": ["1", 1]},
        }
        wf["4"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": req.negative_prompt or "", "clip": ["1", 1]},
        }

        if mode == "text_to_image":
            max_dim = 768 if low_vram and "xl" in ckpt.lower() else 1024
            w = _snap_dim(min(req.width, max_dim))
            h = _snap_dim(min(req.height, max_dim))
            wf["5"] = {
                "class_type": "EmptyLatentImage",
                "inputs": {"width": w, "height": h, "batch_size": 1},
            }
            denoise = 1.0
        elif mode == "image_to_image":
            if not req.source_image:
                raise ValueError("image_to_image requires source_image.")
            img_name = self._upload_image(req.source_image, prefix="i2i")
            wf["10"] = {"class_type": "LoadImage", "inputs": {"image": img_name}}
            wf["5"] = {
                "class_type": "VAEEncode",
                "inputs": {"pixels": ["10", 0], "vae": vae_ref},
            }
            denoise = max(0.05, min(1.0, float(req.denoise)))
        elif mode == "inpaint":
            if not req.source_image or not req.mask_image:
                raise ValueError("inpaint requires both source_image and mask_image.")
            img_name = self._upload_image(req.source_image, prefix="inp_src")
            mask_name = self._upload_image(req.mask_image, prefix="inp_msk")
            wf["10"] = {"class_type": "LoadImage", "inputs": {"image": img_name}}
            wf["11"] = {"class_type": "LoadImage", "inputs": {"image": mask_name}}
            wf["12"] = {
                "class_type": "ImageToMask",
                "inputs": {"image": ["11", 0], "channel": "red"},
            }
            wf["5"] = {
                "class_type": "VAEEncodeForInpaint",
                "inputs": {
                    "pixels": ["10", 0],
                    "vae": vae_ref,
                    "mask": ["12", 0],
                    "grow_mask_by": int(req.extra.get("grow_mask_by", 8)),
                },
            }
            denoise = max(0.1, min(1.0, float(req.denoise or 0.85)))
        elif mode == "outpaint":
            if not req.source_image:
                raise ValueError("outpaint requires source_image.")
            img_name = self._upload_image(req.source_image, prefix="out_src")
            pad = req.extra.get("pad") or {}
            wf["10"] = {"class_type": "LoadImage", "inputs": {"image": img_name}}
            wf["11"] = {
                "class_type": "ImagePadForOutpaint",
                "inputs": {
                    "image": ["10", 0],
                    "left": _snap_dim(int(pad.get("left", 128)), lo=0, hi=1024),
                    "top": _snap_dim(int(pad.get("top", 0)), lo=0, hi=1024),
                    "right": _snap_dim(int(pad.get("right", 128)), lo=0, hi=1024),
                    "bottom": _snap_dim(int(pad.get("bottom", 0)), lo=0, hi=1024),
                    "feathering": int(pad.get("feathering", 40)),
                },
            }
            wf["5"] = {
                "class_type": "VAEEncodeForInpaint",
                "inputs": {
                    "pixels": ["11", 0],
                    "vae": vae_ref,
                    "mask": ["11", 1],
                    "grow_mask_by": 8,
                },
            }
            denoise = max(0.1, min(1.0, float(req.denoise or 0.92)))
        else:
            raise ValueError(f"Unsupported ComfyUI workflow mode '{mode}'.")

        wf["6"] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": str(req.extra.get("sampler_name") or "dpmpp_2m"),
                "scheduler": str(req.extra.get("scheduler") or "karras"),
                "denoise": denoise,
                "model": ["1", 0],
                "positive": ["3", 0],
                "negative": ["4", 0],
                "latent_image": ["5", 0],
            },
        }
        wf["7"] = {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["6", 0], "vae": vae_ref},
        }
        wf["8"] = {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": f"pai_{mode}", "images": ["7", 0]},
        }
        return wf, ckpt

    def _run_bg_remove_local(
        self,
        req: ImageGenRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> list[AssetArtifact]:
        if not req.source_image or not req.source_image.is_file():
            raise ValueError("bg_remove requires an existing source_image.")
        output_dir.mkdir(parents=True, exist_ok=True)
        out_rgba = output_dir / f"nobg_{uuid.uuid4().hex[:8]}.png"
        out_mask = output_dir / f"mask_{uuid.uuid4().hex[:8]}.png"
        if on_progress:
            on_progress(15.0, "bg_remove_init", "Running local ONNX background removal")

        comfy_py = self.comfyui_dir / ".venv" / "Scripts" / "python.exe"
        py_exe = str(comfy_py) if comfy_py.is_file() else "python"
        rembg_dir = self.comfyui_dir / "models" / "rembg"
        rembg_dir.mkdir(parents=True, exist_ok=True)
        import os as _os
        env = _os.environ.copy()
        env["U2NET_HOME"] = str(rembg_dir)
        script = (
            "import sys; from pathlib import Path; from PIL import Image; from rembg import remove; "
            "inp = Path(sys.argv[1]); out_rgba = Path(sys.argv[2]); out_mask = Path(sys.argv[3]); "
            "img = Image.open(inp).convert('RGBA'); res = remove(img); res.save(out_rgba, 'PNG'); "
            "res.getchannel('A').save(out_mask, 'PNG'); print(res.width, res.height)"
        )
        proc = subprocess.run(
            [py_exe, "-c", script, str(req.source_image), str(out_rgba), str(out_mask)],
            capture_output=True,
            text=True,
            env=env,
            timeout=180,
        )
        if proc.returncode != 0 or not out_rgba.is_file():
            raise RuntimeError(f"Local bg_remove failed: {proc.stderr or proc.stdout}")

        if on_progress:
            on_progress(95.0, "saving", "Background removal complete")

        has_bria = (rembg_dir / "models" / "bria-rmbg" / "bria-rmbg.onnx").is_file()
        rmbg_model_id = "rembg-bria-2.0" if has_bria else "rembg-u2net"

        with Image.open(out_rgba) as im:
            w, h = im.size
        return [
            AssetArtifact(
                path=out_rgba,
                mime_type="image/png",
                width=w,
                height=h,
                metadata={"model_id": rmbg_model_id, "role": "cutout_rgba"},
            ),
            AssetArtifact(
                path=out_mask,
                mime_type="image/png",
                width=w,
                height=h,
                metadata={"model_id": rmbg_model_id, "role": "alpha_mask"},
            ),
        ]

    def run(
        self,
        req: ImageGenRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        *,
        cancel_check: Callable[[], bool] | None = None,
        low_vram: bool = False,
    ) -> list[AssetArtifact]:
        assert_zero_cost("comfyui_local", self.base_url, zero_cost_mode=ZERO_COST_MODE)
        output_dir.mkdir(parents=True, exist_ok=True)

        if (req.mode or "").strip().lower() == "bg_remove":
            return self._run_bg_remove_local(req, output_dir, on_progress=on_progress)

        client_id = uuid.uuid4().hex
        workflow, model_used = self._build_workflow(req, low_vram=low_vram)
        if on_progress:
            on_progress(5.0, "submitting", f"Submitting {req.mode} workflow to ComfyUI ({model_used})")

        with ws_connect(self._ws_url(client_id), open_timeout=10.0, close_timeout=5.0) as ws:
            resp = self._session.post(
                f"{self.base_url}/prompt",
                json={"prompt": workflow, "client_id": client_id},
                timeout=30.0,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"ComfyUI rejected prompt ({resp.status_code}): {resp.text}")
            prompt_id = str(resp.json()["prompt_id"])

            deadline = time.monotonic() + float(req.extra.get("timeout_s", 300.0))
            while True:
                if cancel_check and cancel_check():
                    self.interrupt()
                    raise InterruptedError("ComfyUI job cancelled.")
                if time.monotonic() > deadline:
                    self.interrupt()
                    raise TimeoutError("ComfyUI generation timed out.")

                try:
                    raw_msg = ws.recv(timeout=1.0)
                except TimeoutError:
                    continue
                if isinstance(raw_msg, bytes):
                    continue  # preview binary frame
                msg = json.loads(raw_msg)
                mtype = msg.get("type")
                mdata = msg.get("data") or {}
                if mdata.get("prompt_id") and mdata.get("prompt_id") != prompt_id:
                    continue

                if mtype == "progress":
                    val = float(mdata.get("value") or 0)
                    mx = max(1.0, float(mdata.get("max") or 1))
                    pct = 10.0 + (val / mx) * 80.0
                    if on_progress:
                        on_progress(pct, "sampling", f"Sampling step {int(val)}/{int(mx)}")
                elif mtype == "execution_error":
                    exc_msg = str(mdata.get("exception_message") or mdata)
                    raise RuntimeError(f"ComfyUI execution error: {exc_msg}")
                elif mtype == "executing" and mdata.get("node") is None:
                    break

        hist_resp = self._session.get(f"{self.base_url}/history/{prompt_id}", timeout=15.0)
        hist_resp.raise_for_status()
        entry = hist_resp.json().get(prompt_id) or {}
        outputs = entry.get("outputs") or {}

        artifacts: list[AssetArtifact] = []
        for _node_id, node_out in outputs.items():
            for img_info in node_out.get("images") or []:
                fname = img_info["filename"]
                sub = img_info.get("subfolder", "")
                ftype = img_info.get("type", "output")
                view_resp = self._session.get(
                    f"{self.base_url}/view",
                    params={"filename": fname, "subfolder": sub, "type": ftype},
                    timeout=30.0,
                )
                view_resp.raise_for_status()
                dest = output_dir / f"{uuid.uuid4().hex[:8]}_{Path(fname).name}"
                dest.write_bytes(view_resp.content)
                with Image.open(dest) as im:
                    w, h = im.size
                artifacts.append(
                    AssetArtifact(
                        path=dest,
                        mime_type="image/png",
                        width=w,
                        height=h,
                        metadata={
                            "model_id": model_used,
                            "comfyui_prompt_id": prompt_id,
                            "mode": req.mode,
                        },
                    )
                )

        if not artifacts:
            raise RuntimeError(f"ComfyUI prompt '{prompt_id}' finished with zero output images.")
        if on_progress:
            on_progress(98.0, "finalizing", f"Generated {len(artifacts)} image(s) with {model_used}")
        return artifacts
