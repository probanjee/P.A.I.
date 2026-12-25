"""3D Holographic Image Studio tool (auto-discovered by core/action_loader.py)."""
from __future__ import annotations

from pathlib import Path

from core import artifact_registry
from core.holo_3d_viewer import generate_holo_image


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
    desc = prompt or source or "futuristic holographic core"
    out_path, mode = generate_holo_image(desc)
    if player and hasattr(player, "open_holo_studio"):
        player.open_holo_studio(str(out_path))
    label = (
        "Gemini 3D Image" if "image" in mode
        else ("AI 3D Blueprint" if mode == "gemini-blueprint" else "Procedural 3D Hologram")
    )
    return (
        f"Created 3D-style hologram ({label}) and opened it in the holographic studio "
        f"with gesture support. Exact saved path: {out_path}"
    )


TOOL = {
    "name": "holo_studio",
    "version": "2.0.0",
    "security_tier": "normal",
    "description": (
        "Opens PAI's special 3D Holographic Image Studio window/widget. Can generate "
        "3D-style holographic images (saved under C:\\Users\\prosu\\OneDrive\\Desktop\\PaiProjects\\HoloImages), "
        "open an existing image into a 3D multi-layer scene, toggle webcam finger/hand gestures "
        "(zoom via pinch, rotate via palm, skeleton brake layer separation via finger splay/two hands), "
        "or adjust zoom/rotation/skeleton separation directly."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["generate", "open", "transform", "gestures", "close"],
                "description": "Operation to perform in the 3D Holographic Studio.",
            },
            "prompt": {
                "type": "STRING",
                "description": "Description of the 3D image to generate (for action='generate').",
            },
            "source": {
                "type": "STRING",
                "description": "Existing image path or name (for action='open').",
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
