"""Local zero-cost Qwen2.5-VL 3B image understanding provider via Ollama."""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path
from typing import Any

import requests
from PIL import Image

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.providers.base import (
    ProgressCallback,
    ProviderCapability,
    ProviderMetadata,
    VisionUnderstandingProvider,
    VisionUnderstandingRequest,
    VisionUnderstandingResult,
)


def _encode_image_for_vlm(path: Path, max_side: int = 1280) -> str:
    """Resize oversized images cleanly for fast 3B quantized VLM tokenization."""
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if max(rgb.size) > max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")


class QwenVLUnderstandProvider(VisionUnderstandingProvider):
    """Runs quantized Qwen2.5-VL 3B locally through Ollama (ZERO_COST_MODE safe)."""

    def __init__(
        self,
        *,
        ollama_url: str | None = None,
        model_name: str = "qwen2.5vl:3b",
        timeout_s: float = 120.0,
    ):
        cfg = get_config()
        self.base_url = (ollama_url or cfg.ollama_url).rstrip("/")
        self.preferred_model = model_name
        self.timeout_s = float(timeout_s)
        self.metadata = ProviderMetadata(
            provider_id="qwen2.5vl_local",
            display_name="Qwen2.5-VL 3B (Local Ollama)",
            runtime="ollama",
            node_role="secondary",
            capabilities=(ProviderCapability.UNDERSTAND,),
            vram_req_mb=3400,
            endpoint_url=self.base_url,
            is_paid=False,
        )
        super().__init__()
        self._session = requests.Session()

    def _installed_models(self) -> list[str]:
        r = self._session.get(f"{self.base_url}/api/tags", timeout=5.0)
        r.raise_for_status()
        models = r.json().get("models") or []
        return [str(m.get("name")) for m in models if m.get("name")]

    def resolve_model(self) -> str:
        installed = self._installed_models()
        if not installed:
            raise RuntimeError(f"No models found in local Ollama at {self.base_url}.")
        pref = self.preferred_model.lower()
        for name in installed:
            if name.lower() == pref:
                return name
        for name in installed:
            low = name.lower()
            if "qwen2.5vl" in low or "qwen2.5-vl" in low or "qwen3-vl" in low or "llava" in low:
                return name
        raise RuntimeError(
            f"Vision model '{self.preferred_model}' is not installed in Ollama ({installed}). "
            f"Run: ollama pull {self.preferred_model}"
        )

    def health(self) -> dict[str, Any]:
        try:
            installed = self._installed_models()
            selected: str | None = None
            try:
                selected = self.resolve_model()
            except Exception:
                selected = None
            return {
                "ok": bool(selected),
                "url": self.base_url,
                "installed_models": installed,
                "selected_model": selected,
            }
        except Exception as exc:
            return {"ok": False, "url": self.base_url, "error": str(exc)}

    def analyze(
        self,
        req: VisionUnderstandingRequest,
        on_progress: ProgressCallback | None = None,
    ) -> VisionUnderstandingResult:
        assert_zero_cost(self.metadata.provider_id, self.base_url, zero_cost_mode=ZERO_COST_MODE)
        if not req.image_path.is_file():
            raise FileNotFoundError(f"Image file not found: {req.image_path}")

        if on_progress:
            on_progress(10.0, "vlm_prepare", "Preparing image for Qwen2.5-VL analysis")

        model = self.resolve_model()
        img_b64 = _encode_image_for_vlm(req.image_path)

        question = (req.question or "Describe this image in detail and identify all visible objects.").strip()
        extra_goal = (req.enhance_prompt or "").strip()

        sys_prompt = (
            "You are P.A.I.'s local visual intelligence analyzer. Inspect the image accurately and "
            "answer strictly based on visual evidence (never fabricate elements not visible). "
            "Return ONLY valid JSON with keys: "
            "\"summary\" (concise accurate description & answer), "
            "\"objects\" (array of distinct visible object names), "
            "\"suggested_prompt\" (an improved image-generation prompt matching the real image's style without adding neon or wireframe unless actually present)."
        )
        user_prompt = question
        if extra_goal:
            user_prompt = f"{question}\nPrompt-enhancement goal: {extra_goal}"

        if on_progress:
            on_progress(35.0, "vlm_infer", f"Running local vision inference ({model})")

        resp = self._session.post(
            f"{self.base_url}/api/chat",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt, "images": [img_b64]},
                ],
                "stream": False,
                "format": "json",
                "keep_alive": 0,  # free VRAM immediately after inference
                "options": {"temperature": 0.2, "num_predict": 420},
            },
            timeout=self.timeout_s,
        )
        resp.raise_for_status()
        payload = resp.json()
        raw_text = str((payload.get("message") or {}).get("content") or "").strip()

        if on_progress:
            on_progress(90.0, "vlm_parse", "Parsing structured vision output")

        summary = raw_text
        objects: list[str] = []
        suggested: str | None = None

        m = re.search(r"\{.*\}", raw_text, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed.get("summary"), str) and parsed["summary"].strip():
                    summary = parsed["summary"].strip()
                if isinstance(parsed.get("objects"), list):
                    objects = [str(x).strip() for x in parsed["objects"] if str(x).strip()]
                if isinstance(parsed.get("suggested_prompt"), str) and parsed["suggested_prompt"].strip():
                    suggested = parsed["suggested_prompt"].strip()
            except Exception:
                pass

        if on_progress:
            on_progress(100.0, "completed", "Vision understanding complete")

        return VisionUnderstandingResult(
            summary=summary,
            objects=objects,
            suggested_prompt=suggested,
            raw_response={
                "model_id": model,
                "eval_count": payload.get("eval_count"),
                "prompt_eval_count": payload.get("prompt_eval_count"),
                "total_duration_ns": payload.get("total_duration"),
                "load_duration_ns": payload.get("load_duration"),
            },
        )
