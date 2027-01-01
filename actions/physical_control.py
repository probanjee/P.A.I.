"""Environmental CV & safety-clamped robotics control tool (auto-discovered)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from core import confirm
from cognitive_engine.physical.engine import get_physical_engine

_CREATOR_MODES = frozenset({"creator", "unconfigured"})


def _parse_json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def physical_control(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "status").strip().lower()
    sec_mode = getattr(security_manager, "mode", "normal") if security_manager is not None else "normal"
    eng = get_physical_engine()

    # Emergency stop ALWAYS executes immediately in any biometric state
    if action == "emergency_stop":
        reason = str(params.get("reason") or "user_emergency_stop").strip()
        res = eng.emergency_stop(reason=reason, security_mode=sec_mode)
        if player and hasattr(player, "open_sovereign_deck"):
            player.open_sovereign_deck("physical")
        return (
            f"[ESTOP_ENGAGED] Emergency stop latched (reason={res['reason']}). "
            f"Notified actuators={res['notified']}, unreachable={res['unreachable']}."
        )

    if sec_mode == "locked":
        return "Access locked: complete 3D face verification before inspecting or controlling physical systems."

    if action == "status":
        st = eng.status()
        if player and hasattr(player, "open_sovereign_deck"):
            player.open_sovereign_deck("physical")
        return (
            f"Physical Engine status: e_stop_active={st['e_stop_active']} "
            f"(reason='{st['e_stop_reason']}'), actuators={st['actuator_count']}, online={st['online_count']}."
        )

    if action in ("analyze_scene", "motion_check"):
        img_raw = str(params.get("image_path") or "").strip()
        temp_capture: Path | None = None
        if img_raw:
            img_path = Path(img_raw)
        else:
            try:
                from actions.screen_processor import _capture_screen

                source = str(params.get("source") or "screen").strip().lower()
                raw_bytes, _mime = _capture_screen(source)
                if not raw_bytes:
                    return f"Could not capture frame from '{source}' (camera/display unavailable)."
                tf = tempfile.NamedTemporaryFile(prefix="pai_c4_cap_", suffix=".jpg", delete=False)
                tf.write(raw_bytes)
                tf.close()
                temp_capture = Path(tf.name)
                img_path = temp_capture
            except Exception as exc:
                return f"Frame capture unavailable: {exc}"

        try:
            prev_raw = str(params.get("prev_image_path") or "").strip()
            obs = eng.analyze_scene(
                img_path,
                source=str(params.get("source") or "camera"),
                prev_image_path=Path(prev_raw) if prev_raw else None,
                use_vlm=bool(params.get("use_vlm", False)),
                use_sam2=bool(params.get("use_sam2", False)),
                question=str(params.get("question") or "Identify visible objects, obstacles, or workspace hazards."),
                security_mode=sec_mode,
            )
            warn = f" Warnings={obs['warnings']}" if obs["warnings"] else ""
            if player and hasattr(player, "refresh_sovereign_deck"):
                player.refresh_sovereign_deck("physical")
            return f"[SCENE_OK] {obs['summary']} Objects={obs['objects']}.{warn}"
        except Exception as exc:
            return f"Scene inspection failed: {exc}"
        finally:
            if temp_capture is not None:
                temp_capture.unlink(missing_ok=True)

    # All registration & actuation mutations require Creator biometric verification
    if sec_mode not in _CREATOR_MODES:
        return (
            f"Access denied: physical actuation requires Creator biometric verification "
            f"(3D Face + Passive Voice). Current mode: '{sec_mode}'."
        )

    if action == "register_actuator":
        try:
            limits = _parse_json_obj(params.get("joint_limits")) or None
            entry = eng.actuators.register_actuator(
                actuator_id=str(params.get("actuator_id") or "").strip(),
                name=str(params.get("name") or "").strip(),
                protocol=str(params.get("protocol") or "mqtt").strip().lower(),
                endpoint=str(params.get("endpoint") or "").strip(),
                command_topic=str(params.get("command_topic") or ""),
                telemetry_topic=str(params.get("telemetry_topic") or ""),
                joint_limits=limits,
                max_velocity_pct=float(params.get("max_velocity_pct", 60.0)),
                watchdog_timeout_s=float(params.get("watchdog_timeout_s", 30.0)),
            )
            return (
                f"Registered actuator '{entry['name']}' (id={entry['actuator_id']}, "
                f"proto={entry['protocol']}, max_vel={entry['max_velocity_pct']}%)."
            )
        except Exception as exc:
            return f"Could not register actuator: {exc}"

    if action == "clear_estop":
        return confirm.request(
            key="physical_clear_estop",
            title="Clear Physical Emergency Stop",
            detail="Creator confirmation required before clearing latched robotics E-stop.",
            run=lambda m=sec_mode: (
                f"Cleared physical E-stop (actuators_refreshed={eng.clear_estop(security_mode=m)['actuators_refreshed']})."
            ),
        )

    actuator_ref = str(params.get("actuator_id") or params.get("name") or "").strip()
    if not actuator_ref:
        return "Specify `actuator_id` (or `name`) for this actuator command."

    if action == "heartbeat":
        ok = eng.actuators.record_heartbeat(actuator_ref, state=_parse_json_obj(params.get("command_params")))
        return f"Heartbeat recorded for '{actuator_ref}'." if ok else f"Unknown actuator '{actuator_ref}'."

    if action == "remove_actuator":
        return confirm.request(
            key=f"physical_remove:{actuator_ref}",
            title=f"Remove actuator '{actuator_ref}'",
            detail=f"Remove actuator '{actuator_ref}' from safety registry?",
            run=lambda aid=actuator_ref: (
                f"Removed actuator '{aid}'." if eng.actuators.remove_actuator(aid) else f"Unknown actuator '{aid}'."
            ),
        )

    if action in ("move_joint", "set_velocity", "home"):
        estop, reason = eng.actuators.is_estop_active()
        if estop:
            return f"[ESTOP_ENGAGED] Cannot command '{actuator_ref}': E-stop is latched ({reason})."
        act_entry = eng.actuators.get_actuator(actuator_ref)
        if act_entry is None:
            return f"[NO_HARDWARE_CONNECTED] Unknown or disconnected actuator '{actuator_ref}'."

        cmd_params = _parse_json_obj(params.get("command_params"))
        if params.get("joint") is not None:
            cmd_params["joint"] = str(params["joint"])
        if params.get("target") is not None:
            cmd_params["target"] = float(params["target"])
        if params.get("velocity_pct") is not None:
            cmd_params["velocity_pct"] = float(params["velocity_pct"])

        # Pre-check joint bounds before prompting HUD confirmation
        if "joint" in cmd_params and ("target" in cmd_params or "angle" in cmd_params):
            j = str(cmd_params["joint"])
            bounds = (act_entry.get("joint_limits") or {}).get(j)
            val = float(cmd_params.get("target", cmd_params.get("angle")))
            if bounds is None:
                return f"[UNKNOWN_JOINT] Joint '{j}' is not in safety limit profile for '{actuator_ref}'."
            if val < float(bounds[0]) or val > float(bounds[1]):
                return f"[JOINT_LIMIT_EXCEEDED] Target {val} for joint '{j}' exceeds [{bounds[0]}, {bounds[1]}]."

        return confirm.request(
            key=f"physical_motion:{act_entry['actuator_id']}:{action}",
            title=f"Physical {action} on '{act_entry['name']}'",
            detail=f"Target: {act_entry['protocol']} @ {act_entry['endpoint']} params={json.dumps(cmd_params)}",
            run=lambda aid=act_entry["actuator_id"], cmd=action, cp=cmd_params, m=sec_mode: (
                lambda r: f"[{r.status}] {r.detail}"
            )(eng.execute_motion(aid, cmd, cp, security_mode=m)[0]),
        )

    return f"Unsupported physical_control action '{action}'."


TOOL = {
    "name": "physical_control",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Environmental Computer Vision (OpenCV, Qwen2.5-VL 3B, SAM 2.1) and safety-clamped robotics/actuator hub. "
        "emergency_stop is always active immediately in any mode. Motion, homing, calibration, and clearing E-stop "
        "require Creator biometric verification plus HUD confirmation and enforce joint/velocity/watchdog clamps."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "emergency_stop",
                    "clear_estop",
                    "analyze_scene",
                    "motion_check",
                    "register_actuator",
                    "heartbeat",
                    "move_joint",
                    "set_velocity",
                    "home",
                    "remove_actuator",
                ],
                "description": "Physical vision or actuator operation.",
            },
            "image_path": {"type": "STRING", "description": "Path to frame for scene/motion CV analysis."},
            "prev_image_path": {"type": "STRING", "description": "Optional baseline frame path for motion diff."},
            "source": {"type": "STRING", "description": "Frame source tag (camera | screen)."},
            "use_vlm": {"type": "BOOLEAN", "description": "Invoke local Qwen2.5-VL 3B via Ollama."},
            "use_sam2": {"type": "BOOLEAN", "description": "Invoke GPU-mutexed SAM 2.1 2D mask segmentation."},
            "question": {"type": "STRING", "description": "Scene understanding question for Qwen2.5-VL."},
            "actuator_id": {"type": "STRING", "description": "Registered actuator identifier or name."},
            "name": {"type": "STRING", "description": "Friendly actuator name when registering."},
            "protocol": {"type": "STRING", "enum": ["mqtt", "http_rest"]},
            "endpoint": {"type": "STRING", "description": "Local/LAN MQTT broker URI or HTTP controller URL."},
            "joint": {"type": "STRING", "description": "Target joint name (base | shoulder | elbow | wrist | gripper)."},
            "target": {"type": "NUMBER", "description": "Target joint angle/position within configured bounds."},
            "velocity_pct": {"type": "NUMBER", "description": "Requested velocity percentage (capped at max_velocity_pct)."},
            "reason": {"type": "STRING", "description": "Optional reason when triggering emergency_stop."},
        },
        "required": ["action"],
    },
    "handler": physical_control,
}
