"""Local Ollama-powered prompt intelligence & style-intent classification."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import requests

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config

_DEFAULT_NEGATIVE = (
    "blurry, out of focus, low resolution, jpeg artifacts, watermark, text overlay, "
    "signature, deformed anatomy, extra limbs, duplicate face"
)

_TECH_HOLO_KEYWORDS = (
    "hologram",
    "holographic",
    "wireframe",
    "blueprint",
    "cad schematic",
    "cybernetic hud",
)


@dataclass(frozen=True)
class PromptEnhancement:
    raw_prompt: str
    enhanced_prompt: str
    negative_prompt: str
    style_intent: str
    optimizer_model: str | None


def infer_style_intent(prompt: str, requested_style: str | None = None) -> str:
    req = (requested_style or "").strip().lower()
    if req and req != "auto":
        return req
    low = (prompt or "").lower()
    if any(k in low for k in _TECH_HOLO_KEYWORDS):
        return "technical_hologram"
    if any(k in low for k in ("photo", "photograph", "dslr", "portrait", "realistic", "8k photo", "camera")):
        return "photorealistic"
    if any(k in low for k in ("anime", "manga", "cel shaded", "studio ghibli")):
        return "anime"
    if any(k in low for k in ("product shot", "studio lighting", "commercial", "e-commerce")):
        return "product"
    if any(k in low for k in ("architecture", "interior", "exterior", "building", "isometric room")):
        return "architectural"
    if any(k in low for k in ("painting", "watercolor", "oil", "sketch", "illustration", "concept art")):
        return "illustration"
    return "natural"


def optimize_prompt_local(
    raw_prompt: str,
    *,
    requested_style: str | None = None,
    negative_prompt: str | None = None,
    use_ollama: bool = True,
    ollama_url: str | None = None,
    ollama_model: str | None = None,
    timeout_s: float = 30.0,
) -> PromptEnhancement:
    """Enhance user prompt strictly matching user intent (never forces neon/wireframe)."""
    clean_raw = (raw_prompt or "").strip()
    if not clean_raw:
        clean_raw = "a clean high-detail subject on a neutral background"

    style_intent = infer_style_intent(clean_raw, requested_style)
    neg = (negative_prompt or "").strip() or _DEFAULT_NEGATIVE

    if not use_ollama:
        return PromptEnhancement(
            raw_prompt=clean_raw,
            enhanced_prompt=clean_raw,
            negative_prompt=neg,
            style_intent=style_intent,
            optimizer_model=None,
        )

    cfg = get_config()
    base_url = (ollama_url or cfg.ollama_url).rstrip("/")
    assert_zero_cost("local_ollama_prompt", base_url, zero_cost_mode=ZERO_COST_MODE)

    installed_tags: list[str] = []
    try:
        tags = requests.get(f"{base_url}/api/tags", timeout=2.0).json().get("models") or []
        installed_tags = [str(m.get("name") or "") for m in tags if m.get("name")]
    except Exception:
        installed_tags = []

    model = ollama_model
    if not model:
        try:
            from memory.config_manager import load_api_keys
            cand = (load_api_keys().get("llm_model") or "").strip() or None
            if cand and (not installed_tags or cand in installed_tags):
                model = cand
        except Exception:
            model = None
    if not model and installed_tags:
        model = installed_tags[0]

    if not model:
        return PromptEnhancement(
            raw_prompt=clean_raw,
            enhanced_prompt=clean_raw,
            negative_prompt=neg,
            style_intent=style_intent,
            optimizer_model=None,
        )

    sys_msg = (
        "You refine image generation prompts for Stable Diffusion XL. "
        "Preserve the user's exact subject, colors, lighting, and artistic style. "
        "CRITICAL: NEVER add neon, cyan, hologram, sci-fi glow, or wireframe unless the user explicitly asked for it. "
        "Output ONLY valid JSON: {\"enhanced_prompt\": \"...\", \"negative_prompt\": \"...\", \"style_intent\": \"...\"}."
    )
    user_msg = json.dumps({"prompt": clean_raw, "requested_style": style_intent})

    try:
        resp = requests.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": user_msg},
                ],
                "stream": False,
                "format": "json",
                "keep_alive": 0,  # immediately release Ollama RAM/VRAM after prompt prep
                "options": {"temperature": 0.3, "num_predict": 140},
            },
            timeout=timeout_s,
        )
        resp.raise_for_status()
        content = str((resp.json().get("message") or {}).get("content") or "").strip()
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            enh = str(parsed.get("enhanced_prompt") or "").strip()
            p_neg = str(parsed.get("negative_prompt") or "").strip()
            p_style = str(parsed.get("style_intent") or style_intent).strip().lower()
            if enh:
                # Guard against unsolicited neon/wireframe hallucinations
                if style_intent != "technical_hologram" and not any(
                    k in clean_raw.lower() for k in ("neon", "cyan", "wireframe", "hologram")
                ):
                    enh = re.sub(r"\b(neon|cybernetic wireframe|holographic glow)\b", "", enh, flags=re.IGNORECASE)
                    enh = re.sub(r"\s{2,}", " ", enh).strip(" ,")
                return PromptEnhancement(
                    raw_prompt=clean_raw,
                    enhanced_prompt=enh or clean_raw,
                    negative_prompt=p_neg or neg,
                    style_intent=p_style or style_intent,
                    optimizer_model=model,
                )
    except Exception:
        pass

    return PromptEnhancement(
        raw_prompt=clean_raw,
        enhanced_prompt=clean_raw,
        negative_prompt=neg,
        style_intent=style_intent,
        optimizer_model=None,
    )
