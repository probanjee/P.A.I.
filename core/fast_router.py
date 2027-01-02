"""Ultra-low-latency local fast-path router (<150 ms) for unambiguous desktop commands.

Handles clear, self-contained local commands without blocking on remote LLM
round-trips, strictly enforcing `SecurityManager` and never intercepting open-ended
queries, external comms, deletion, or multi-step reasoning tasks.
"""
from __future__ import annotations

import re
import time
from typing import Callable, Optional

from core.latency_tracker import get_latency_tracker

_KNOWN_APP_NAMES = (
    "notepad", "chrome", "google chrome", "edge", "firefox", "brave",
    "calculator", "explorer", "file explorer", "vscode", "visual studio code",
    "terminal", "cmd", "powershell", "spotify", "vlc", "paint", "settings",
    "task manager", "obsidian", "notion",
)

_QUESTION_START_RE = re.compile(
    r"^\s*(what|why|how|who|where|when|which|explain|describe|compare|summarize|write|draft|think)\b",
    re.IGNORECASE,
)

_CHAIN_RE = re.compile(r"\b(and then|after that|also|while|because|if|then)\b", re.IGNORECASE)
_OPEN_APP_RE = re.compile(r"^\s*(?:open|launch|start)\s+([a-zA-Z0-9 ._-]{2,28})\s*[.!]?\s*$", re.IGNORECASE)
_VOL_PCT_RE = re.compile(r"^\s*(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?\s*[.!]?\s*$", re.IGNORECASE)


def match_fast_command(text: str) -> Optional[tuple[str, dict, str]]:
    """Return ``(tool_name, args, spoken_ack)`` or ``None`` if full LLM routing is needed."""
    raw = (text or "").strip()
    if not raw or len(raw) > 56 or "?" in raw:
        return None
    if _QUESTION_START_RE.match(raw) or _CHAIN_RE.search(raw):
        return None

    low = re.sub(r"[.!,]+$", "", raw.lower().strip())
    low = re.sub(r"\s+", " ", low)

    # Audio & Settings
    if low in ("mute", "mute audio", "mute sound", "mute volume"):
        return ("computer_settings", {"action": "mute"}, "Muted.")
    if low in ("unmute", "unmute audio", "unmute sound", "unmute volume"):
        return ("computer_settings", {"action": "unmute"}, "Unmuted.")
    if low in ("volume up", "increase volume", "louder"):
        return ("computer_settings", {"action": "volume_up"}, "Volume up.")
    if low in ("volume down", "decrease volume", "quieter", "lower volume"):
        return ("computer_settings", {"action": "volume_down"}, "Volume down.")
    m_vol = _VOL_PCT_RE.match(low)
    if m_vol:
        lvl = max(0, min(100, int(m_vol.group(1))))
        return ("computer_settings", {"action": "set_volume", "value": lvl}, f"Volume set to {lvl}%.")
    if low in ("brightness up", "increase brightness"):
        return ("computer_settings", {"action": "brightness_up"}, "Brightness increased.")
    if low in ("brightness down", "decrease brightness"):
        return ("computer_settings", {"action": "brightness_down"}, "Brightness lowered.")
    if low in ("minimize window", "minimise window"):
        return ("computer_settings", {"action": "minimize_window"}, "Window minimized.")
    if low in ("maximize window", "maximise window", "full screen"):
        return ("computer_settings", {"action": "maximize_window"}, "Window maximized.")

    # Media controls
    if low in ("stop video", "close video", "stop media"):
        return ("video_player", {"action": "stop"}, "Playback stopped.")
    if low in ("mute video",):
        return ("video_player", {"action": "mute"}, "Video muted.")
    if low in ("unmute video",):
        return ("video_player", {"action": "unmute"}, "Video unmuted.")

    # Holographic workspace shortcuts
    if low in ("open studio", "open 3d studio", "open holo studio"):
        return ("holo_studio", {"action": "open"}, "3D Studio opened.")
    if low in ("close studio", "close 3d studio", "close holo studio"):
        return ("holo_studio", {"action": "close"}, "3D Studio closed.")

    # Exact safe app launch
    m_open = _OPEN_APP_RE.match(low)
    if m_open:
        cand = m_open.group(1).strip().lower()
        if cand in _KNOWN_APP_NAMES:
            return ("open_app", {"app_name": cand}, f"Opening {cand}.")

    return None


def try_fast_route(
    text: str,
    action_registry,
    security_manager=None,
    ctx: dict | None = None,
    notify_fn: Callable[[str], None] | None = None,
) -> tuple[bool, str, str]:
    """Execute a safe deterministic local command immediately if matched.

    Returns ``(handled, result_text, spoken_ack)``.
    """
    matched = match_fast_command(text)
    if matched is None:
        return False, "", ""

    tool_name, args, ack = matched
    if action_registry is None or not action_registry.has(tool_name):
        return False, "", ""

    if security_manager is not None:
        allowed_res = security_manager.is_tool_allowed(tool_name)
        allowed = allowed_res[0] if isinstance(allowed_res, tuple) else bool(allowed_res)
        if not allowed:
            return False, "", ""

    t0 = time.perf_counter()
    res = action_registry.run(tool_name, args, ctx or {})
    ms = (time.perf_counter() - t0) * 1000.0
    get_latency_tracker().record("fast_path_ms", ms)
    if notify_fn:
        try:
            notify_fn(f"FAST [{ms:.0f} ms] {tool_name}({args}) -> {str(res)[:80]}")
        except Exception:
            pass
    return True, str(res or ack), ack
