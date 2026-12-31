"""Visual Intelligence Orchestrator — natural-language multi-engine routing under ZERO_COST_MODE."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import requests

from visual_engine.config import VISUAL_ENGINE_RELEASE, ZERO_COST_MODE, ZeroCostViolationError, assert_zero_cost, get_config
from visual_engine.permissions import (
    VISUAL_ANALYZE,
    VISUAL_CLOUD_INFER,
    VISUAL_EDIT,
    VISUAL_EXPORT,
    VISUAL_GENERATE,
    VISUAL_RECONSTRUCT,
    VISUAL_RIG,
    VISUAL_SEGMENT,
    check_visual_permission,
)
from visual_engine.prompts import infer_style_intent
from visual_engine.queue.broker import RedisVisualBroker

_CLOUD_PROVIDER_RE = re.compile(
    r"\b(openai|dall[- ]?e|midjourney|flux\.?2\s*\[?\s*pro\s*\]?|bfl\s+api|replicate|runway|meshy|tripo\s+api|paid\s+api|cloud\s+gpu)\b",
    re.IGNORECASE,
)

TASK_PERMISSION_MAP: dict[str, str] = {
    "text_to_image": VISUAL_GENERATE,
    "image_to_image": VISUAL_EDIT,
    "inpaint": VISUAL_EDIT,
    "outpaint": VISUAL_EDIT,
    "bg_remove": VISUAL_EDIT,
    "upscale": VISUAL_EDIT,
    "understand": VISUAL_ANALYZE,
    "segment": VISUAL_SEGMENT,
    "reconstruct_3d": VISUAL_RECONSTRUCT,
    "mesh_process": VISUAL_RECONSTRUCT,
    "mesh_explode": VISUAL_RECONSTRUCT,
    "rig_inspect": VISUAL_RIG,
    "auto_rig": VISUAL_RIG,
    "export": VISUAL_EXPORT,
    "procedural_tech": VISUAL_GENERATE,
}


@dataclass(frozen=True)
class OrchestrationPlan:
    task_type: str
    permission: str
    provider_id: str
    endpoint_url: str | None
    payload: dict[str, Any]
    style_intent: str
    classifier_model: str
    target_node_id: str | None = None
    reason: str = ""


class VisualIntelligenceOrchestrator:
    """Routes natural-language visual requests across P.A.I. engines while enforcing ZERO_COST_MODE."""

    def __init__(
        self,
        *,
        broker: RedisVisualBroker | None = None,
        ollama_url: str | None = None,
        node_id: str | None = None,
    ):
        cfg = get_config()
        self.cfg = cfg
        self.ollama_url = (ollama_url or cfg.ollama_url).rstrip("/")
        self.node_id = node_id or cfg.node_id
        self.broker = broker or RedisVisualBroker(
            redis_url=cfg.redis_url,
            database_url=cfg.postgres_url,
            heartbeat_timeout_s=cfg.heartbeat_timeout_s,
        )

    def _classify_heuristic(
        self,
        request_text: str,
        *,
        source_asset_id: str | None = None,
        mask_asset_id: str | None = None,
    ) -> str:
        low = (request_text or "").lower()
        if re.search(r"\b(rig|auto[- ]?rig|rigging|skeleton|armature|rigify|bones)\b", low):
            if any(k in low for k in ("auto", "add bone", "generate skeleton", "rig my", "rig this")):
                return "auto_rig"
            return "rig_inspect"
        if any(k in low for k in ("explode", "exploded view", "separate islands", "separate components")):
            return "mesh_explode"
        if any(k in low for k in ("3d", "reconstruct", "glb", "triposr", "sf3d", "turn into mesh")):
            if source_asset_id and any(k in low for k in ("export", "obj", "stl", "validate", "decimate")):
                return "mesh_process"
            if any(k in low for k in ("convert", "make 3d", "reconstruct", "turn", "from image", "into 3d", "glb")) and source_asset_id:
                return "reconstruct_3d"
        if any(k in low for k in ("segment", "cut out", "isolate object", "sam 2", "sam2", "extract mask")):
            if source_asset_id:
                return "segment"
        if any(k in low for k in ("understand", "describe", "what is in", "analyze", "caption", "identify object", "qwen")):
            if source_asset_id:
                return "understand"
        if mask_asset_id and source_asset_id:
            return "inpaint"
        if any(k in low for k in ("remove background", "remove bg", "transparent background")) and source_asset_id:
            return "bg_remove"
        if any(k in low for k in ("upscale", "4x", "higher resolution")) and source_asset_id:
            return "upscale"
        if any(k in low for k in ("outpaint", "expand canvas", "widen scene")) and source_asset_id:
            return "outpaint"
        if any(k in low for k in ("edit", "modify", "change the", "make it", "refine", "img2img")) and source_asset_id:
            return "image_to_image"
        if any(k in low for k in ("procedural wireframe", "technical hologram renderer")):
            return "procedural_tech"
        return "text_to_image"

    def _classify_with_ollama(
        self,
        request_text: str,
        *,
        has_source: bool,
        has_mask: bool,
        timeout_s: float = 15.0,
    ) -> tuple[str | None, str]:
        assert_zero_cost("local_ollama_orchestrator", self.ollama_url, zero_cost_mode=ZERO_COST_MODE)
        try:
            tags_resp = requests.get(f"{self.ollama_url}/api/tags", timeout=2.0)
            tags = tags_resp.json().get("models") or []
            installed = [str(m.get("name") or "") for m in tags if m.get("name")]
        except Exception:
            return None, "heuristic"

        if not installed:
            return None, "heuristic"
        model = next((m for m in installed if "llama3" in m.lower()), installed[0])

        allowed_tasks = [
            "text_to_image",
            "image_to_image",
            "inpaint",
            "outpaint",
            "bg_remove",
            "upscale",
            "understand",
            "segment",
            "reconstruct_3d",
            "mesh_explode",
            "mesh_process",
            "rig_inspect",
            "auto_rig",
            "procedural_tech",
        ]
        sys_msg = (
            "You are P.A.I.'s local Visual Intelligence Orchestrator. "
            f"Choose ONE task_type from: {', '.join(allowed_tasks)}. "
            "If has_source is false, never pick image_to_image/inpaint/understand/segment/reconstruct_3d; pick text_to_image (or procedural_tech only if user asked for procedural wireframe). "
            'Output ONLY JSON: {"task_type": "..."}'
        )
        usr_msg = json.dumps({"request": request_text, "has_source": has_source, "has_mask": has_mask})
        try:
            resp = requests.post(
                f"{self.ollama_url}/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": usr_msg},
                    ],
                    "stream": False,
                    "format": "json",
                    "keep_alive": 0,
                    "options": {"temperature": 0.0, "num_predict": 48},
                },
                timeout=timeout_s,
            )
            resp.raise_for_status()
            txt = str((resp.json().get("message") or {}).get("content") or "").strip()
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            if m:
                cand = str(json.loads(m.group(0)).get("task_type") or "").strip().lower()
                if cand in allowed_tasks:
                    if not has_source and cand in (
                        "image_to_image",
                        "inpaint",
                        "outpaint",
                        "bg_remove",
                        "upscale",
                        "understand",
                        "segment",
                        "reconstruct_3d",
                        "mesh_explode",
                        "mesh_process",
                        "rig_inspect",
                        "auto_rig",
                    ):
                        return "text_to_image", model
                    return cand, model
        except Exception:
            pass
        return None, "heuristic"

    def plan(
        self,
        request_text: str,
        *,
        source_asset_id: str | None = None,
        mask_asset_id: str | None = None,
        reference_asset_id: str | None = None,
        task_override: str | None = None,
        use_ollama: bool = True,
        style_intent: str = "auto",
        explode_factor: float = 0.75,
        export_formats: list[str] | None = None,
        target_node_id: str | None = None,
    ) -> OrchestrationPlan:
        """Build a zero-cost execution plan from natural language + optional source IDs."""
        text = (request_text or "").strip()
        if not text:
            raise ValueError("Visual orchestration request cannot be empty.")

        if _CLOUD_PROVIDER_RE.search(text) and ZERO_COST_MODE:
            raise ZeroCostViolationError(
                "Blocked by ZERO_COST_MODE: requested paid/cloud visual provider is prohibited. "
                "Only local zero-cost models (SDXL, Qwen2.5-VL, SAM 2.1, TripoSR, Blender) may run."
            )

        heur_task = self._classify_heuristic(
            text, source_asset_id=source_asset_id, mask_asset_id=mask_asset_id
        )
        classifier_model = "heuristic"
        task = (task_override or "").strip().lower()
        if not task:
            if heur_task != "text_to_image" or not use_ollama:
                task = heur_task
            else:
                llm_task, classifier_model = self._classify_with_ollama(
                    text,
                    has_source=bool(source_asset_id),
                    has_mask=bool(mask_asset_id),
                )
                task = llm_task or heur_task

        perm = TASK_PERMISSION_MAP.get(task, VISUAL_GENERATE)
        resolved_style = infer_style_intent(text, style_intent)

        if task == "procedural_tech":
            return OrchestrationPlan(
                task_type="procedural_tech",
                permission=VISUAL_GENERATE,
                provider_id="procedural_tech",
                endpoint_url=None,
                payload={"prompt": text, "renderer": "procedural_tech"},
                style_intent="technical_hologram",
                classifier_model=classifier_model,
                target_node_id=self.node_id,
                reason="Explicitly requested technical procedural hologram renderer.",
            )

        if task in ("text_to_image", "image_to_image", "inpaint", "outpaint", "bg_remove", "upscale"):
            payload: dict[str, Any] = {
                "prompt": text,
                "style_intent": resolved_style,
                "width": 1024 if task == "text_to_image" else 768,
                "height": 1024 if task == "text_to_image" else 768,
                "enhance_prompt": False,
            }
            if source_asset_id:
                payload["source_asset_id"] = source_asset_id
            if mask_asset_id:
                payload["mask_asset_id"] = mask_asset_id
            if reference_asset_id:
                payload["reference_asset_id"] = reference_asset_id
            return OrchestrationPlan(
                task_type=task,
                permission=perm,
                provider_id="comfyui_local",
                endpoint_url=self.cfg.comfyui_url,
                payload=payload,
                style_intent=resolved_style,
                classifier_model=classifier_model,
                target_node_id=target_node_id or self.node_id,
                reason=f"Routed image task '{task}' to local ComfyUI SDXL.",
            )

        if task == "understand":
            return OrchestrationPlan(
                task_type="understand",
                permission=VISUAL_ANALYZE,
                provider_id="qwen25vl_local",
                endpoint_url=self.cfg.ollama_url,
                payload={"source_asset_id": source_asset_id, "question": text},
                style_intent="natural",
                classifier_model=classifier_model,
                target_node_id=target_node_id,
                reason="Routed image understanding to local Qwen2.5-VL 3B.",
            )

        if task == "segment":
            return OrchestrationPlan(
                task_type="segment",
                permission=VISUAL_SEGMENT,
                provider_id="sam2_local",
                endpoint_url=None,
                payload={"source_asset_id": source_asset_id, "auto_everything": True, "max_masks": 8},
                style_intent="natural",
                classifier_model=classifier_model,
                target_node_id=target_node_id,
                reason="Routed object segmentation to local SAM 2.1 small (2D mask only).",
            )

        if task == "reconstruct_3d":
            return OrchestrationPlan(
                task_type="reconstruct_3d",
                permission=VISUAL_RECONSTRUCT,
                provider_id="local_3d_recon",
                endpoint_url=None,
                payload={
                    "source_asset_id": source_asset_id,
                    "export_formats": list(export_formats or ["glb", "obj", "stl"]),
                    "separate_islands": True,
                    "fallback_allowed": True,
                },
                style_intent="natural",
                classifier_model=classifier_model,
                target_node_id=target_node_id,
                reason="Routed image-to-3D reconstruction to TripoSR/SF3D fallback + Blender.",
            )

        if task in ("mesh_explode", "mesh_process", "export"):
            ops = ["validate", "normalize", "separate_islands"]
            exp_val = 0.0
            if task == "mesh_explode":
                ops.append("explode_islands")
                exp_val = float(explode_factor or 0.75)
            return OrchestrationPlan(
                task_type="mesh_process",
                permission=perm,
                provider_id="blender_headless",
                endpoint_url=None,
                payload={
                    "source_asset_id": source_asset_id,
                    "operations": ops,
                    "explode_factor": exp_val,
                    "export_formats": list(export_formats or ["glb", "obj", "stl"]),
                },
                style_intent="natural",
                classifier_model=classifier_model,
                target_node_id=target_node_id,
                reason=f"Routed Blender mesh automation ('{task}') with geometric islands only.",
            )

        # rig_inspect / auto_rig
        rig_mode = "auto_rig_static" if task == "auto_rig" else "inspect"
        return OrchestrationPlan(
            task_type="rig_inspect",
            permission=VISUAL_RIG,
            provider_id="blender_rigging_inspector",
            endpoint_url=None,
            payload={
                "source_asset_id": source_asset_id,
                "mode": rig_mode,
            },
            style_intent="natural",
            classifier_model=classifier_model,
            target_node_id=target_node_id,
            reason="Routed skeleton/Rigify check with honest static-scan non-fabrication gate.",
        )

    def submit(
        self,
        request_text: str,
        *,
        security_manager: Any = None,
        source_asset_id: str | None = None,
        mask_asset_id: str | None = None,
        reference_asset_id: str | None = None,
        task_override: str | None = None,
        use_ollama: bool = True,
        style_intent: str = "auto",
        explode_factor: float = 0.75,
        export_formats: list[str] | None = None,
        target_node_id: str | None = None,
    ) -> dict[str, Any]:
        """Authorize, validate zero-cost compliance, and enqueue persistent job (except procedural_tech)."""
        try:
            plan = self.plan(
                request_text,
                source_asset_id=source_asset_id,
                mask_asset_id=mask_asset_id,
                reference_asset_id=reference_asset_id,
                task_override=task_override,
                use_ollama=use_ollama,
                style_intent=style_intent,
                explode_factor=explode_factor,
                export_formats=export_formats,
                target_node_id=target_node_id,
            )
        except ZeroCostViolationError:
            # Verify cloud gate reporting too
            dec = check_visual_permission(security_manager, VISUAL_CLOUD_INFER, zero_cost_mode=ZERO_COST_MODE)
            raise PermissionError(dec.reason)

        dec = check_visual_permission(security_manager, plan.permission, zero_cost_mode=ZERO_COST_MODE)
        if not dec.allowed:
            raise PermissionError(dec.reason)

        if plan.task_type == "procedural_tech":
            return {
                "ok": True,
                "release": VISUAL_ENGINE_RELEASE,
                "zero_cost_mode": ZERO_COST_MODE,
                "mode": "procedural_tech_direct",
                "plan": {
                    "task_type": plan.task_type,
                    "provider_id": plan.provider_id,
                    "classifier_model": plan.classifier_model,
                    "reason": plan.reason,
                },
                "job": None,
            }

        user_label = getattr(security_manager, "user_label", "local") if security_manager else "local"
        sec_mode = getattr(security_manager, "mode", "normal") if security_manager else "normal"
        job = self.broker.enqueue_job(
            task_type=plan.task_type,
            input_payload=plan.payload,
            user_label=user_label,
            security_mode=sec_mode,
            target_node_id=plan.target_node_id,
            resource_profile="balanced" if plan.task_type in ("text_to_image", "reconstruct_3d") else "high",
            raw_prompt=request_text,
            style_intent=plan.style_intent,
            provider_id=plan.provider_id,
            endpoint_url=plan.endpoint_url,
        )
        return {
            "ok": True,
            "release": VISUAL_ENGINE_RELEASE,
            "zero_cost_mode": ZERO_COST_MODE,
            "mode": "queued",
            "plan": {
                "task_type": plan.task_type,
                "permission": plan.permission,
                "provider_id": plan.provider_id,
                "classifier_model": plan.classifier_model,
                "reason": plan.reason,
            },
            "job": job,
        }
