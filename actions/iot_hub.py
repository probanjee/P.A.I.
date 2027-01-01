"""Creator-gated Ubiquitous Control & IoT Hub tool (auto-discovered by action_loader)."""
from __future__ import annotations

import json
from typing import Any

from core import confirm
from cognitive_engine.iot.adapters import assert_iot_endpoint_allowed
from cognitive_engine.iot.hub import get_iot_hub

_CREATOR_MODES = frozenset({"creator", "unconfigured"})


def _parse_params(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def iot_hub(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    sec_mode = getattr(security_manager, "mode", "normal") if security_manager is not None else "normal"
    if sec_mode not in _CREATOR_MODES:
        return (
            f"Access denied: IoT Hub control is restricted to Creator biometric verification "
            f"(3D Face + Passive Voice). Current mode: '{sec_mode}'."
        )

    hub = get_iot_hub()
    action = str(params.get("action") or "status").strip().lower()

    if action == "status":
        st = hub.status()
        if player and hasattr(player, "open_sovereign_deck"):
            player.open_sovereign_deck("iot")
        return (
            f"IoT Hub active (zero_cost={st['zero_cost_mode']}): "
            f"{st['device_count']} device(s) registered, {st['online_count']} reachable "
            f"(protocols={st['protocols']})."
        )

    if action == "list_devices":
        devs = hub.list_devices(
            room=params.get("room"),
            device_type=params.get("device_type"),
        )
        if player and hasattr(player, "open_sovereign_deck"):
            player.open_sovereign_deck("iot")
        if not devs:
            return "No IoT devices registered yet."
        lines = [
            f"- {d['name']} (id={d['device_id']}, room={d['room']}, type={d['device_type']}, "
            f"proto={d['protocol']}, online={d['online']}, endpoint={d['endpoint']})"
            for d in devs
        ]
        return "Registered local/LAN IoT devices:\n" + "\n".join(lines)

    if action == "register_device":
        try:
            name = str(params.get("name") or "").strip()
            protocol = str(params.get("protocol") or "mqtt").strip().lower()
            endpoint = str(params.get("endpoint") or "").strip()
            caps = params.get("capabilities")
            if isinstance(caps, str):
                caps = [c.strip() for c in caps.split(",") if c.strip()]
            dev = hub.register_device(
                device_id=str(params.get("device_id") or "").strip(),
                name=name,
                protocol=protocol,
                endpoint=endpoint,
                room=str(params.get("room") or "general"),
                device_type=str(params.get("device_type") or "custom"),
                command_topic=str(params.get("command_topic") or ""),
                telemetry_topic=str(params.get("telemetry_topic") or ""),
                capabilities=caps if isinstance(caps, list) else None,
                requires_confirmation=bool(params.get("requires_confirmation", False)),
            )
            return (
                f"Registered IoT device '{dev['name']}' (id={dev['device_id']}, "
                f"protocol={dev['protocol']}, endpoint={dev['endpoint']})."
            )
        except Exception as exc:
            return f"Could not register IoT device: {exc}"

    device_ref = str(params.get("device_id") or params.get("name") or "").strip()
    if not device_ref:
        return "Specify `device_id` (or `name`) for this IoT Hub operation."

    if action == "telemetry":
        res = hub.query_telemetry(device_ref, security_mode=sec_mode)
        return f"[{res.status}] {res.detail} State={json.dumps(res.observed_state)}"

    if action == "remove_device":
        dev = hub.get_device(device_ref)
        if dev is None:
            return f"Unknown IoT device '{device_ref}'."
        return confirm.request(
            key=f"iot_remove:{dev['device_id']}",
            title=f"Remove IoT device '{dev['name']}'",
            detail=f"Remove '{dev['name']}' ({dev['protocol']} @ {dev['endpoint']}) from local registry?",
            run=lambda did=dev["device_id"], m=sec_mode, dname=dev["name"]: (
                f"Removed IoT device '{dname}' ({did})."
                if hub.remove_device(did, security_mode=m)
                else f"Device '{did}' was not present."
            ),
        )

    if action == "wake_host":
        dev = hub.get_device(device_ref)
        if dev is None and (":" in device_ref or "-" in device_ref):
            temp_dev = {
                "device_id": "adhoc_wol",
                "name": device_ref,
                "protocol": "wol",
                "endpoint": device_ref,
                "command_topic": str(params.get("broadcast_ip") or "255.255.255.255"),
            }
            res = hub._adapter_for("wol").execute(temp_dev, "wake", _parse_params(params.get("command_params")))
            return f"[{res.status}] {res.detail}"
        res = hub.execute_command(
            device_ref,
            "wake",
            _parse_params(params.get("command_params")),
            security_mode=sec_mode,
        )
        return f"[{res.status}] {res.detail}"

    if action == "control":
        command = str(params.get("command") or "").strip()
        if not command:
            return "Specify `command` (for example: turn_on, turn_off, set_brightness, toggle, lock, unlock)."
        cmd_params = _parse_params(params.get("command_params"))
        dev = hub.get_device(device_ref)
        if dev is None:
            return f"Unknown IoT device '{device_ref}'."

        try:
            assert_iot_endpoint_allowed(dev["protocol"], dev["endpoint"])
        except Exception as exc:
            return f"Blocked by ZERO_COST_MODE: {exc}"

        needs_conf, reason = hub.requires_human_confirmation(dev, command, cmd_params)
        if needs_conf:
            return confirm.request(
                key=f"iot_cmd:{dev['device_id']}:{command}",
                title=f"IoT {command} on '{dev['name']}'",
                detail=f"{reason} Target: {dev['protocol']} @ {dev['endpoint']} params={json.dumps(cmd_params)}",
                run=lambda did=dev["device_id"], c=command, cp=cmd_params, m=sec_mode: (
                    lambda r: f"[{r.status}] {r.detail} State={json.dumps(r.observed_state)}"
                )(hub.execute_command(did, c, cp, security_mode=m, confirmed_by="hud_confirm")),
            )

        res = hub.execute_command(dev["device_id"], command, cmd_params, security_mode=sec_mode)
        if player and hasattr(player, "refresh_sovereign_deck"):
            player.refresh_sovereign_deck("iot")
        return f"[{res.status}] {res.detail} State={json.dumps(res.observed_state)}"

    return f"Unsupported iot_hub action '{action}'."


TOOL = {
    "name": "iot_hub",
    "version": "1.0.0",
    "security_tier": "creator",
    "description": (
        "Local/LAN Ubiquitous Control & IoT Hub (MQTT, HTTP/REST, Wake-on-LAN). "
        "Strictly Creator-only under ZERO_COST_MODE. Supports device registration, telemetry checks, "
        "LAN host wake-up, and hardware control (locks, relays, thermostats, and removals wait for "
        "on-screen HUD confirmation and never pretend success if unreachable)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "list_devices",
                    "register_device",
                    "telemetry",
                    "control",
                    "wake_host",
                    "remove_device",
                ],
                "description": "IoT Hub operation to perform.",
            },
            "device_id": {"type": "STRING", "description": "Registered device ID or friendly name."},
            "name": {"type": "STRING", "description": "Friendly device name (when registering)."},
            "protocol": {
                "type": "STRING",
                "enum": ["mqtt", "http_rest", "wol"],
                "description": "Local protocol adapter.",
            },
            "endpoint": {
                "type": "STRING",
                "description": "Local/LAN MQTT broker/topic URI, LAN HTTP URL, or MAC address for WOL.",
            },
            "room": {"type": "STRING", "description": "Room/zone filter or assignment."},
            "device_type": {
                "type": "STRING",
                "description": "light | relay | sensor | thermostat | lock | wol_host | custom",
            },
            "command_topic": {"type": "STRING", "description": "MQTT publish topic or HTTP relative command path."},
            "telemetry_topic": {"type": "STRING", "description": "MQTT telemetry topic or HTTP relative state path."},
            "command": {"type": "STRING", "description": "Device command for action='control'."},
            "command_params": {
                "type": "STRING",
                "description": "Optional JSON object string of parameters (e.g. '{\"brightness\": 80}').",
            },
            "requires_confirmation": {
                "type": "BOOLEAN",
                "description": "Require HUD confirmation before sending state-mutating commands.",
            },
        },
        "required": ["action"],
    },
    "handler": iot_hub,
}
