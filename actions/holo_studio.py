"""3D Holographic Image Studio tool (auto-discovered by core/action_loader.py)."""
from __future__ import annotations

from pathlib import Path

from core import artifact_registry
from core.holo_3d_viewer import generate_holo_image, get_visual_workspace_url


def holo_studio(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "generate").strip().lower()
    prompt = str(params.get("prompt") or "").strip()
    source = str(params.get("source") or "").strip()

    if action == "open_workspace":
        import webbrowser
        url = get_visual_workspace_url()
        webbrowser.open(url)
        return f"Opened Web Visual Workspace at {url}"

    if action == "close":
        if player and hasattr(player, "close_holo_studio"):
            player.close_holo_studio()
        return "Closed the 3D Holographic Image Studio."

    if action == "gestures":
        enable = bool(params.get("enabled", True))
        if player and hasattr(player, "set_holo_gestures"):
            player.set_holo_gestures(enable)
        return f"Hand gesture tracking {'enabled' if enable else 'disabled'} on the 3D Holographic Studio."

    if action == "transform":
        if player and hasattr(player, "transform_holo_studio"):
            player.transform_holo_studio(
                zoom=params.get("zoom"),
                explode=params.get("separation"),
                yaw=params.get("yaw"),
                pitch=params.get("pitch"),
            )
        return "Updated the 3D hologram view."

    if action == "open":
        found = artifact_registry.find_artifact(source or "last")
        if found is None or not found.is_file():
            return f"Image not found: '{source}'. Save or generate one first."
        if player and hasattr(player, "open_holo_studio"):
            player.open_holo_studio(str(found))
        return f"Opened 3D hologram from exact path: {found}"

    # generate (default)
    desc = prompt or source or "detailed product photograph on studio table"
    renderer = str(params.get("renderer") or "auto").strip().lower()
    mode_op = str(params.get("mode") or "text_to_image").strip().lower()
    src_path = None
    if source:
        found_src = artifact_registry.find_artifact(source)
        if found_src and found_src.is_file():
            src_path = found_src
    out_path, mode = generate_holo_image(
        desc, renderer=renderer, mode=mode_op, source_path=src_path
    )
    if player and hasattr(player, "open_holo_studio"):
        player.open_holo_studio(str(out_path))
    label = (
        "Procedural Technical Renderer"
        if mode == "procedural_tech"
        else f"Local ComfyUI ({mode})"
    )
    return (
        f"Generated image preview ({label}) and opened it in the studio. "
        f"Exact saved path: {out_path}"
    )


TOOL = {
    "name": "holo_studio",
    "version": "2.1.0",
    "security_tier": "normal",
    "description": (
        "Opens PAI's Visual & 3D Studio widget. Generates real local AI images via "
        "ComfyUI/SDXL following user intent (saved under PaiProjects/HoloImages and VisualAssets), "
        "supports image-to-image/upscale/bg-removal or optional technical wireframe rendering "
        "(renderer='procedural_tech'), opens existing images, and controls zoom/rotation/gestures."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["generate", "open", "open_workspace", "transform", "gestures", "close"],
                "description": "Operation to perform in the Visual Studio.",
            },
            "prompt": {
                "type": "STRING",
                "description": "Description of the image to generate or edit (for action='generate').",
            },
            "source": {
                "type": "STRING",
                "description": "Existing image path or name (for action='open' or image editing).",
            },
            "renderer": {
                "type": "STRING",
                "enum": ["auto", "procedural_tech"],
                "description": "Default 'auto' uses real local AI generation; 'procedural_tech' uses optional wireframe renderer.",
            },
            "mode": {
                "type": "STRING",
                "enum": ["text_to_image", "image_to_image", "bg_remove", "upscale"],
                "description": "Image generation/editing operation when action='generate'.",
            },
            "zoom": {
                "type": "NUMBER",
                "description": "Zoom multiplier between 0.45 and 2.8 (for action='transform').",
            },
            "separation": {
                "type": "NUMBER",
                "description": "Skeleton brake explosion separation between 0.0 and 1.0.",
            },
            "yaw": {
                "type": "NUMBER",
                "description": "Horizontal 3D rotation in radians.",
            },
            "pitch": {
                "type": "NUMBER",
                "description": "Vertical 3D rotation in radians.",
            },
            "enabled": {
                "type": "BOOLEAN",
                "description": "Enable/disable webcam hand gesture tracking (for action='gestures').",
            },
        },
        "required": ["action"],
    },
    "handler": holo_studio,
}
