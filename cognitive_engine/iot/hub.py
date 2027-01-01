"""Central IoT hub manager combining protocol adapters, Postgres audit log, and safety checks."""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cognitive_engine.iot.adapters import (
    BaseIoTAdapter,
    HttpRestIoTAdapter,
    IoTExecutionResult,
    MqttIoTAdapter,
    WakeOnLanAdapter,
    assert_iot_endpoint_allowed,
)
from cognitive_engine.iot.models import IoTCommandLog, IoTDevice, ensure_iot_tables
from visual_engine.config import ZERO_COST_MODE

_CONFIRM_ACTIONS = frozenset({
    "lock",
    "unlock",
    "power_off",
    "turn_off",
    "cut_power",
    "reboot",
    "factory_reset",
    "remove_device",
    "set_temperature",
    "disarm",
})
_CONFIRM_DEVICE_TYPES = frozenset({"lock", "thermostat", "security_panel"})
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow_iso() -> str:
    return _utcnow().isoformat()


def _pai_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


class IoTHubManager:
    """Thread-safe local/LAN IoT device registry, telemetry inspector, and gated actuator."""

    def __init__(
        self,
        *,
        devices_path: Path | None = None,
        database_url: str | None = None,
        sync_postgres: bool = True,
        sync_cognition: bool | None = None,
        mqtt_timeout_s: float = 3.0,
        http_timeout_s: float = 3.0,
    ):
        root = _pai_root()
        self.devices_path = (devices_path or (root / "memory" / "iot_devices.json")).resolve()
        self.database_url = database_url
        self.sync_postgres = bool(sync_postgres)
        # Only log to global Cognition service automatically when running with main PAI paths
        self.sync_cognition = (devices_path is None) if sync_cognition is None else bool(sync_cognition)
        self._lock = threading.RLock()
        self._pg_ready: bool | None = None
        self._adapters: dict[str, BaseIoTAdapter] = {
            "mqtt": MqttIoTAdapter(timeout_s=mqtt_timeout_s),
            "http_rest": HttpRestIoTAdapter(timeout_s=http_timeout_s),
            "wol": WakeOnLanAdapter(),
        }

    def _ensure_pg(self) -> bool:
        if not self.sync_postgres:
            return False
        if self._pg_ready is None:
            self._pg_ready = ensure_iot_tables(self.database_url)
        return bool(self._pg_ready)

    def _load_registry_unlocked(self) -> dict[str, dict[str, Any]]:
        if not self.devices_path.is_file():
            return {}
        try:
            raw = json.loads(self.devices_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
        return {}

    def _save_registry_unlocked(self, data: dict[str, dict[str, Any]]) -> None:
        self.devices_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.devices_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.devices_path)

    def _adapter_for(self, protocol: str) -> BaseIoTAdapter:
        proto = (protocol or "").strip().lower()
        if proto not in self._adapters:
            raise ValueError(f"Unsupported IoT protocol '{protocol}'. Expected mqtt | http_rest | wol.")
        return self._adapters[proto]

    def _sync_pg_device(self, dev: dict[str, Any]) -> None:
        if not self._ensure_pg():
            return
        try:
            from visual_engine.config import get_config
            from visual_engine.db.session import session_scope

            url = self.database_url or get_config().postgres_url
            with session_scope(url) as db:
                row = db.get(IoTDevice, dev["device_id"])
                if row is None:
                    row = IoTDevice(
                        device_id=dev["device_id"],
                        name=dev["name"],
                        protocol=dev["protocol"],
                        endpoint=dev["endpoint"],
                    )
                    db.add(row)
                row.name = dev["name"]
                row.room = dev.get("room", "general")
                row.device_type = dev.get("device_type", "custom")
                row.protocol = dev["protocol"]
                row.endpoint = dev["endpoint"]
                row.command_topic = dev.get("command_topic", "")
                row.telemetry_topic = dev.get("telemetry_topic", "")
                row.capabilities_json = list(dev.get("capabilities") or [])
                row.state_json = dict(dev.get("state") or {})
                row.requires_confirmation = bool(dev.get("requires_confirmation", False))
                row.online = bool(dev.get("online", False))
                if dev.get("last_seen"):
                    row.last_seen = _utcnow()
        except Exception:
            pass

    def _log_pg_command(
        self,
        *,
        device_id: str,
        action: str,
        params: dict[str, Any],
        outcome: str,
        confirmed_by: str,
        security_mode: str,
        detail: str,
    ) -> str:
        log_id = str(uuid.uuid4())
        if not self._ensure_pg():
            return log_id
        try:
            from visual_engine.config import get_config
            from visual_engine.db.session import session_scope

            url = self.database_url or get_config().postgres_url
            with session_scope(url) as db:
                db.add(
                    IoTCommandLog(
                        id=log_id,
                        device_id=device_id,
                        action=action,
                        params_json=dict(params or {}),
                        outcome=outcome,
                        confirmed_by=confirmed_by,
                        security_mode=security_mode,
                        detail=detail[:1000],
                    )
                )
        except Exception:
            pass
        return log_id

    def register_device(
        self,
        *,
        device_id: str = "",
        name: str,
        protocol: str,
        endpoint: str,
        room: str = "general",
        device_type: str = "custom",
        command_topic: str = "",
        telemetry_topic: str = "",
        capabilities: list[str] | None = None,
        requires_confirmation: bool = False,
    ) -> dict[str, Any]:
        """Validate zero-cost/LAN endpoint rules and register a device."""
        proto = (protocol or "").strip().lower()
        self._adapter_for(proto)
        assert_iot_endpoint_allowed(proto, endpoint)

        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Device name cannot be empty.")

        slug = _SLUG_RE.sub("_", (device_id or clean_name).strip().lower()).strip("_") or f"dev_{uuid.uuid4().hex[:6]}"
        entry = {
            "device_id": slug,
            "name": clean_name,
            "room": (room or "general").strip(),
            "device_type": (device_type or "custom").strip().lower(),
            "protocol": proto,
            "endpoint": endpoint.strip(),
            "command_topic": (command_topic or "").strip(),
            "telemetry_topic": (telemetry_topic or "").strip(),
            "capabilities": list(capabilities or []),
            "state": {},
            "requires_confirmation": bool(requires_confirmation),
            "online": False,
            "last_seen": None,
            "created_at": _utcnow_iso(),
        }

        with self._lock:
            reg = self._load_registry_unlocked()
            if slug in reg and reg[slug].get("created_at"):
                entry["created_at"] = reg[slug]["created_at"]
            reg[slug] = entry
            self._save_registry_unlocked(reg)

        self._sync_pg_device(entry)
        return dict(entry)

    def remove_device(self, device_id: str, *, security_mode: str = "creator") -> bool:
        with self._lock:
            reg = self._load_registry_unlocked()
            existed = device_id in reg
            if existed:
                reg.pop(device_id, None)
                self._save_registry_unlocked(reg)

        if existed and self._ensure_pg():
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope

                url = self.database_url or get_config().postgres_url
                with session_scope(url) as db:
                    row = db.get(IoTDevice, device_id)
                    if row is not None:
                        db.delete(row)
            except Exception:
                pass
        if existed:
            self._log_pg_command(
                device_id=device_id,
                action="remove_device",
                params={},
                outcome="executed",
                confirmed_by="hud_confirm",
                security_mode=security_mode,
                detail="Device removed from local registry.",
            )
        return existed

    def get_device(self, device_id_or_name: str) -> dict[str, Any] | None:
        key = (device_id_or_name or "").strip()
        if not key:
            return None
        with self._lock:
            reg = self._load_registry_unlocked()
            if key in reg:
                return dict(reg[key])
            low = key.lower()
            for dev in reg.values():
                if dev["device_id"].lower() == low or dev["name"].lower() == low:
                    return dict(dev)
            return None

    def list_devices(
        self,
        *,
        room: str | None = None,
        device_type: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            reg = self._load_registry_unlocked()
            out = [dict(v) for v in reg.values()]
        if room:
            r_low = room.strip().lower()
            out = [d for d in out if (d.get("room") or "").lower() == r_low]
        if device_type:
            t_low = device_type.strip().lower()
            out = [d for d in out if (d.get("device_type") or "").lower() == t_low]
        out.sort(key=lambda d: (d.get("room") or "", d.get("name") or ""))
        return out

    def requires_human_confirmation(
        self,
        device: dict[str, Any] | None,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Return (needs_confirm, reason) for sensitive/physical actuation gates."""
        act = (action or "").strip().lower()
        p = dict(params or {})
        if act == "remove_device":
            return True, "Removing a registered IoT device requires explicit Creator confirmation."
        if device is None:
            return False, ""
        if device.get("requires_confirmation"):
            return True, f"Device '{device.get('name')}' requires interactive HUD confirmation."
        if (device.get("device_type") or "").lower() in _CONFIRM_DEVICE_TYPES and act not in ("telemetry", "status"):
            return True, f"Safety-critical device type '{device.get('device_type')}' requires HUD confirmation."
        if act in _CONFIRM_ACTIONS:
            return True, f"Action '{act}' modifies physical power/security state and requires HUD confirmation."
        if str(p.get("state", "")).strip().lower() in ("off", "unlock", "disarm") and device.get("device_type") in ("relay", "lock"):
            return True, f"State change '{p.get('state')}' on '{device.get('name')}' requires HUD confirmation."
        return False, ""

    def query_telemetry(self, device_id_or_name: str, *, security_mode: str = "creator") -> IoTExecutionResult:
        dev = self.get_device(device_id_or_name)
        if dev is None:
            return IoTExecutionResult(ok=False, status="NOT_FOUND", detail=f"Unknown device '{device_id_or_name}'.")

        adapter = self._adapter_for(dev["protocol"])
        res = adapter.query_state(dev)
        with self._lock:
            reg = self._load_registry_unlocked()
            cur = reg.get(dev["device_id"])
            if cur is not None:
                cur["online"] = bool(res.ok)
                if res.ok:
                    cur["last_seen"] = _utcnow_iso()
                    if res.observed_state:
                        cur["state"] = {**(cur.get("state") or {}), **res.observed_state}
                reg[dev["device_id"]] = cur
                self._save_registry_unlocked(reg)
                dev = dict(cur)

        self._sync_pg_device(dev)
        self._log_pg_command(
            device_id=dev["device_id"],
            action="telemetry",
            params={},
            outcome="executed" if res.ok else "unreachable",
            confirmed_by="read_only",
            security_mode=security_mode,
            detail=res.detail,
        )
        return res

    def execute_command(
        self,
        device_id_or_name: str,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        security_mode: str = "creator",
        confirmed_by: str = "creator_policy",
    ) -> IoTExecutionResult:
        dev = self.get_device(device_id_or_name)
        if dev is None:
            return IoTExecutionResult(ok=False, status="NOT_FOUND", detail=f"Unknown device '{device_id_or_name}'.")

        act = (action or "").strip()
        p = dict(params or {})
        adapter = self._adapter_for(dev["protocol"])
        res = adapter.execute(dev, act, p)

        with self._lock:
            reg = self._load_registry_unlocked()
            cur = reg.get(dev["device_id"])
            if cur is not None:
                cur["online"] = bool(res.ok)
                if res.ok:
                    cur["last_seen"] = _utcnow_iso()
                    if res.observed_state:
                        cur["state"] = {**(cur.get("state") or {}), **res.observed_state}
                reg[dev["device_id"]] = cur
                self._save_registry_unlocked(reg)
                dev = dict(cur)

        self._sync_pg_device(dev)
        self._log_pg_command(
            device_id=dev["device_id"],
            action=act,
            params=p,
            outcome="executed" if res.ok else ("unreachable" if "OFFLINE" in res.status or "UNREACHABLE" in res.status else "failed"),
            confirmed_by=confirmed_by,
            security_mode=security_mode,
            detail=res.detail,
        )

        if self.sync_cognition and res.ok:
            try:
                from cognitive_engine.cognition.cognition_service import get_cognition_service
                get_cognition_service().record_turn(
                    "assistant",
                    f"[IoT] Executed '{act}' on '{dev['name']}' ({dev['device_id']}): {res.status}",
                    security_mode=security_mode,
                    session_id="iot_hub",
                )
            except Exception:
                pass
        return res

    def status(self) -> dict[str, Any]:
        devices = self.list_devices()
        online_count = sum(1 for d in devices if d.get("online"))
        protocols: dict[str, int] = {}
        for d in devices:
            pr = d.get("protocol", "unknown")
            protocols[pr] = protocols.get(pr, 0) + 1
        return {
            "zero_cost_mode": ZERO_COST_MODE,
            "device_count": len(devices),
            "online_count": online_count,
            "protocols": protocols,
            "postgres_enabled": self._ensure_pg(),
        }


_HUB_LOCK = threading.Lock()
_HUB_SINGLETON: IoTHubManager | None = None


def get_iot_hub() -> IoTHubManager:
    global _HUB_SINGLETON
    with _HUB_LOCK:
        if _HUB_SINGLETON is None:
            _HUB_SINGLETON = IoTHubManager()
        return _HUB_SINGLETON


def reset_iot_hub_for_tests() -> None:
    global _HUB_SINGLETON
    with _HUB_LOCK:
        _HUB_SINGLETON = None
