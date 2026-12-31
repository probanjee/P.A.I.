"""Zero-cost open-weight model downloader for HP Omen ComfyUI (stored on D:\\)."""
from __future__ import annotations

import argparse
from pathlib import Path

import requests

from visual_engine.config import get_config

MODEL_SPECS: dict[str, dict] = {
    "sdxl_base": {
        "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
        "subdir": "checkpoints",
        "target_name": "sd_xl_base_1.0.safetensors",
        "min_bytes": 6_000_000_000,
    },
    "sdxl_vae": {
        "url": "https://huggingface.co/madebyollin/sdxl-vae-fp16-fix/resolve/main/sdxl_vae.safetensors",
        "subdir": "vae",
        "target_name": "sdxl_vae.safetensors",
        "min_bytes": 300_000_000,
    },
    "realesrgan_x4": {
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
        "subdir": "upscale_models",
        "target_name": "RealESRGAN_x4plus.pth",
        "min_bytes": 50_000_000,
    },
    "sd15_pruned": {
        "url": "https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5/resolve/main/v1-5-pruned-emaonly.safetensors",
        "subdir": "checkpoints",
        "target_name": "v1-5-pruned-emaonly.safetensors",
        "min_bytes": 3_500_000_000,
    },
}


def download_model(key: str, comfyui_dir: Path) -> Path:
    spec = MODEL_SPECS[key]
    dest_dir = comfyui_dir / "models" / spec["subdir"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / spec["target_name"]
    min_bytes = int(spec["min_bytes"])

    if dest.is_file() and dest.stat().st_size >= min_bytes:
        print(f"[ModelDL] Already present: {dest} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)
        return dest

    url = spec["url"]
    tmp = dest.with_suffix(dest.suffix + ".part")
    existing = tmp.stat().st_size if tmp.is_file() else 0
    headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}

    print(f"[ModelDL] Downloading {key} from {url} (resume={existing / 1e6:.1f} MB)...", flush=True)
    with requests.get(url, headers=headers, stream=True, allow_redirects=True, timeout=60) as resp:
        if resp.status_code == 416:
            # Already fully downloaded in .part
            if tmp.stat().st_size >= min_bytes:
                tmp.replace(dest)
                return dest
            existing = 0
            tmp.unlink(missing_ok=True)
            resp = requests.get(url, stream=True, allow_redirects=True, timeout=60)
        resp.raise_for_status()
        mode = "ab" if resp.status_code == 206 and existing > 0 else "wb"
        written = existing if mode == "ab" else 0
        last_log_mb = int(written / 1e6)
        with tmp.open(mode) as fout:
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                fout.write(chunk)
                written += len(chunk)
                cur_mb = int(written / 1e6)
                if cur_mb - last_log_mb >= 250:
                    print(f"[ModelDL] {key}: {cur_mb} MB downloaded", flush=True)
                    last_log_mb = cur_mb

    if tmp.stat().st_size < min_bytes:
        raise RuntimeError(
            f"Downloaded file {tmp} smaller than expected minimum ({tmp.stat().st_size} < {min_bytes})."
        )
    tmp.replace(dest)
    print(f"[ModelDL] Completed {key}: {dest} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)
    return dest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--models",
        nargs="+",
        default=["sdxl_vae", "realesrgan_x4", "sdxl_base"],
        choices=sorted(MODEL_SPECS.keys()),
    )
    parser.add_argument("--comfy-dir", default=None)
    args = parser.parse_args()
    comfy_dir = Path(args.comfy_dir) if args.comfy_dir else get_config().comfyui_dir
    for k in args.models:
        download_model(k, comfy_dir)


if __name__ == "__main__":
    main()
