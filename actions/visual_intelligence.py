"""Unified P.A.I. Visual Intelligence Engine voice & chat action (auto-discovered)."""
from __future__ import annotations

import time

from core import artifact_registry
from core.holo_3d_viewer import generate_holo_image


def visual_intelligence(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "orchestrate").strip().lower()
    request_text = str(params.get("request") or params.get("prompt") or "").strip()
    source_asset_id = (params.get("source_asset_id") or "").strip() or None
    mask_asset_id = (params.get("mask_asset_id") or "").strip() or None
    task_override = (params.get("task_override") or "").strip() or None
    wait_for_result = bool(params.get("wait", True))

    if action == "open_workspace":
        if player and hasattr(player, "open_holo_studio"):
            player.open_holo_studio()
        return "Opened P.A.I.'s native 3D Holographic Studio widget."

    if not request_text:
        return "Provide a natural-language visual request (e.g. image prompt, segment/analyze/3D request)."

    from visual_engine.config import ZERO_COST_MODE, get_config
    from visual_engine.nodes.assets import LocalAssetStore
    from visual_engine.orchestrator import VisualIntelligenceOrchestrator
    from visual_engine.queue.broker import RedisVisualBroker
    from visual_engine.workers.primary_worker import PrimaryImageWorker

    cfg = get_config()
    broker = RedisVisualBroker(
        redis_url=cfg.redis_url,
        database_url=cfg.postgres_url,
        heartbeat_timeout_s=cfg.heartbeat_timeout_s,
    )
    store = LocalAssetStore(storage_root=cfg.storage_root, database_url=cfg.postgres_url)

    # Resolve friendly path/last artifact when caller passes source_path instead of source_asset_id
    src_hint = str(params.get("source") or "").strip()
    if not source_asset_id and src_hint:
        found = artifact_registry.find_artifact(src_hint)
        if found and found.is_file():
            ext = found.suffix.lower()
            kind = "mesh" if ext in (".glb", ".obj", ".stl") else "image"
            saved = store.save_bytes(
                found.read_bytes(),
                kind=kind,
                filename=found.name,
                label=found.stem[:80],
                origin_node_id=cfg.node_id,
            )
            source_asset_id = saved["id"]

    orch = VisualIntelligenceOrchestrator(broker=broker, node_id=cfg.node_id)
    try:
        out = orch.submit(
            request_text,
            security_manager=security_manager,
            source_asset_id=source_asset_id,
            mask_asset_id=mask_asset_id,
            task_override=task_override,
            use_ollama=bool(params.get("use_ollama", True)),
            style_intent=str(params.get("style_intent") or "auto"),
            explode_factor=float(params.get("explode_factor") or 0.75),
        )
    except PermissionError as exc:
        return f"Visual request blocked by security/ZERO_COST_MODE={ZERO_COST_MODE}: {exc}"
    except Exception as exc:
        return f"Visual orchestration failed: {exc}"

    if out.get("mode") == "procedural_tech_direct":
        out_path, _ = generate_holo_image(request_text, renderer="procedural_tech")
        if player and hasattr(player, "open_holo_studio"):
            player.open_holo_studio(str(out_path))
        return f"Generated optional procedural technical visualization at exact path: {out_path}"

    job = out.get("job") or {}
    jid = job.get("id")
    if not jid or not wait_for_result:
        return f"Queued visual job {jid} via {out['plan']['provider_id']} (zero_cost={ZERO_COST_MODE})."

    # Wait briefly for a live background/secondary worker; poll local primary fallback if still queued
    deadline = time.monotonic() + float(params.get("timeout_s", 120.0))
    worker = PrimaryImageWorker(broker=broker, asset_store=store, allow_local_vision_fallback=True)
    cur = broker.get_job(jid)
    if cur["status"] == "queued":
        time.sleep(0.8)
        cur = broker.get_job(jid)

    while cur["status"] in ("queued", "running", "assigned") and time.monotonic() < deadline:
        if cur["status"] == "queued":
            worker.poll_once()
            cur = broker.get_job(jid)
            if cur["status"] not in ("queued", "running", "assigned"):
                break
        time.sleep(1.0)
        cur = broker.get_job(jid)

    if cur["status"] == "failed":
        return f"Visual job {jid} refused/failed [{cur.get('error_code')}]: {cur.get('error_message')}"
    if cur["status"] != "completed":
        return f"Visual job {jid} is still '{cur['status']}' ({cur.get('stage')}) in the native Holographic Studio queue."

    rs = cur.get("result_summary") or {}
    storage_uri = rs.get("storage_uri")
    if storage_uri and str(storage_uri).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".glb", ".obj", ".stl")):
        if player and hasattr(player, "open_holo_studio"):
            player.open_holo_studio(str(storage_uri))

    if rs.get("summary"):
        return f"[{rs.get('model_id', 'qwen2.5vl:3b')}] {rs['summary']}"
    if rs.get("has_rigging") is False and out["plan"]["task_type"] == "rig_inspect":
        return f"Rig inspection ({cur.get('assigned_node_id')}): has_rigging=False — {rs.get('message')}"
    return (
        f"Visual task '{out['plan']['task_type']}' completed on {cur.get('assigned_node_id')} "
        f"(model={rs.get('model_id')}, vram_peak={rs.get('vram_peak_mb', 0)}MB). "
        f"Asset ID: {rs.get('asset_id')} | Exact path: {storage_uri}"
    )


TOOL = {
    "name": "visual_intelligence",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Routes natural-language visual intelligence requests across P.A.I.'s local zero-cost engines: "
        "ComfyUI SDXL generation/editing, Qwen2.5-VL 3B image understanding, SAM 2.1 segmentation, "
        "TripoSR/SF3D image-to-3D GLB reconstruction, headless Blender exploded-view/export, honest "
        "Rigify inspection (refuses fake auto-rigging), or opening the native PyQt6 Holographic Studio widget."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["orchestrate", "open_workspace"],
                "description": "Use 'orchestrate' for visual/3D tasks or 'open_workspace' to show the native 3D Holographic Studio.",
            },
            "request": {
                "type": "STRING",
                "description": "Natural-language description of what to generate, analyze, segment, reconstruct, or export.",
            },
            "source_asset_id": {
                "type": "STRING",
                "description": "Existing VisualAsset ID for editing, analysis, segmentation, 3D recon, explode, or rig inspect.",
            },
            "source": {
                "type": "STRING",
                "description": "Optional filename or 'last' artifact to load when source_asset_id is omitted.",
            },
            "style_intent": {
                "type": "STRING",
                "description": "Optional style intent ('auto', 'photorealistic', 'product', 'illustration', 'technical_hologram').",
            },
            "explode_factor": {
                "type": "NUMBER",
                "description": "Radial island separation factor when generating Blender exploded views.",
            },
        },
        "required": ["request"],
    },
    "handler": visual_intelligence,
}
