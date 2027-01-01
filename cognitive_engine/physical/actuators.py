"""Safety-clamped modular robotics/actuator bridge reusing local zero-cost transports."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cognitive_engine.iot.adapters import (
    HttpRestIoTAdapter,
    MqttIoTAdapter,
    assert_iot_endpoint_allowed,
)

_DEFAULT_JOINT_LIMITS: dict[str, list[float]] = {
    "base": [-180.0, 180.0],
    "shoulder": [-90.0, 90.0],
    "elbow": [-120.0, 120.0],
    "wrist": [-180.0, 180.0],
    "gripper": [0.0, 100.0],
}
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pai_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


@dataclass
class ActuatorCommandResult:
    ok: bool
    status: str
    detail: str
    observed_state: dict[str, Any] = field(default_factory=dict)
    clamped: bool = False


class SafetyClampedActuatorBridge:
    """Enforces latched E-stop, joint range bounds, velocity caps, and heartbeat watchdogs."""

    def __init__(
        self,
        *,
        actuators_path: Path | None = None,
        mqtt_timeout_s: float = 3.0,
        http_timeout_s: float = 3.0,
    ):
        root = _pai_root()
        self.actuators_path = (actuators_path or (root / "memory" / "physical_actuators.json")).resolve()
        self._lock = threading.RLock()
        self._adapters = {
            "mqtt": MqttIoTAdapter(timeout_s=mqtt_timeout_s),
            "http_rest": HttpRestIoTAdapter(timeout_s=http_timeout_s),
        }

    def _default_doc(self) -> dict[str, Any]:
        return {
            "e_stop_active": False,
            "e_stop_reason": "",
            "e_stop_at": "",
            "actuators": {},
        }

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.actuators_path.is_file():
            return self._default_doc()
        try:
            raw = json.loads(self.actuators_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("e_stop_active", False)
                raw.setdefault("e_stop_reason", "")
                raw.setdefault("e_stop_at", "")
                raw.setdefault("actuators", {})
                return raw
        except Exception:
            pass
        return self._default_doc()

    def _save_unlocked(self, doc: dict[str, Any]) -> None:
        self.actuators_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.actuators_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.actuators_path)

    def register_actuator(
        self,
        *,
        actuator_id: str = "",
        name: str,
        protocol: str,
        endpoint: str,
        command_topic: str = "",
        telemetry_topic: str = "",
        joint_limits: dict[str, list[float]] | None = None,
        max_velocity_pct: float = 60.0,
        watchdog_timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        proto = (protocol or "").strip().lower()
        if proto not in self._adapters:
            raise ValueError(f"Unsupported actuator protocol '{protocol}'. Expected mqtt | http_rest.")
        assert_iot_endpoint_allowed(proto, endpoint)

        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Actuator name cannot be empty.")

        slug = _SLUG_RE.sub("_", (actuator_id or clean_name).strip().lower()).strip("_") or "actuator"
        limits = dict(_DEFAULT_JOINT_LIMITS)
        if joint_limits:
            for k, bounds in joint_limits.items():
                if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
                    lo, hi = float(bounds[0]), float(bounds[1])
                    limits[str(k)] = [min(lo, hi), max(lo, hi)]

        entry = {
            "actuator_id": slug,
            "name": clean_name,
            "protocol": proto,
            "endpoint": endpoint.strip(),
            "command_topic": (command_topic or "").strip(),
            "telemetry_topic": (telemetry_topic or "").strip(),
            "joint_limits": limits,
            "max_velocity_pct": max(1.0, min(100.0, float(max_velocity_pct))),
            "watchdog_timeout_s": max(0.0, float(watchdog_timeout_s)),
            "last_heartbeat_mono": time.monotonic(),
            "last_heartbeat_iso": _utcnow_iso(),
            "online": False,
            "state": {},
        }
        with self._lock:
            doc = self._load_unlocked()
            doc["actuators"][slug] = entry
            self._save_unlocked(doc)
            return dict(entry)

    def remove_actuator(self, actuator_id: str) -> bool:
        with self._lock:
            doc = self._load_unlocked()
            existed = actuator_id in doc["actuators"]
            if existed:
                doc["actuators"].pop(actuator_id, None)
                self._save_unlocked(doc)
            return existed

    def get_actuator(self, actuator_id_or_name: str) -> dict[str, Any] | None:
        key = (actuator_id_or_name or "").strip().lower()
        if not key:
            return None
        with self._lock:
            doc = self._load_unlocked()
            for k, a in doc["actuators"].items():
                if k.lower() == key or str(a.get("name", "")).lower() == key:
                    return dict(a)
        return None

    def list_actuators(self) -> list[dict[str, Any]]:
        with self._lock:
            doc = self._load_unlocked()
            return [dict(v) for v in doc["actuators"].values()]

    def is_estop_active(self) -> tuple[bool, str]:
        with self._lock:
            doc = self._load_unlocked()
            return bool(doc.get("e_stop_active")), str(doc.get("e_stop_reason") or "")

    def trigger_estop(self, reason: str = "emergency_stop_requested") -> dict[str, Any]:
        """Latch software E-stop immediately and broadcast stop packets to known actuators."""
        with self._lock:
            doc = self._load_unlocked()
            doc["e_stop_active"] = True
            doc["e_stop_reason"] = (reason or "emergency_stop_requested")[:200]
            doc["e_stop_at"] = _utcnow_iso()
            self._save_unlocked(doc)
            acts = [dict(v) for v in doc["actuators"].values()]

        notified: list[str] = []
        unreachable: list[str] = []
        for a in acts:
            adapter = self._adapters.get(a["protocol"])
            if adapter is None:
                continue
            dev_view = {"device_id": a["actuator_id"], **a}
            try:
                r = adapter.execute(dev_view, "emergency_stop", {"reason": doc["e_stop_reason"]})
                if r.ok:
                    notified.append(a["actuator_id"])
                else:
                    unreachable.append(a["actuator_id"])
            except Exception:
                unreachable.append(a["actuator_id"])

        return {
            "e_stop_active": True,
            "reason": doc["e_stop_reason"],
            "notified": notified,
            "unreachable": unreachable,
        }

    def clear_estop(self) -> dict[str, Any]:
        with self._lock:
            doc = self._load_unlocked()
            doc["e_stop_active"] = False
            doc["e_stop_reason"] = ""
            doc["e_stop_at"] = ""
            now_m = time.monotonic()
            now_i = _utcnow_iso()
            for a in doc["actuators"].values():
                a["last_heartbeat_mono"] = now_m
                a["last_heartbeat_iso"] = now_i
            self._save_unlocked(doc)
            return {"e_stop_active": False, "actuators_refreshed": len(doc["actuators"])}

    def record_heartbeat(self, actuator_id_or_name: str, *, state: dict[str, Any] | None = None) -> bool:
        with self._lock:
            doc = self._load_unlocked()
            target_key = None
            low = (actuator_id_or_name or "").strip().lower()
            for k, a in doc["actuators"].items():
                if k.lower() == low or str(a.get("name", "")).lower() == low:
                    target_key = k
                    break
            if target_key is None:
                return False
            a = doc["actuators"][target_key]
            a["last_heartbeat_mono"] = time.monotonic()
            a["last_heartbeat_iso"] = _utcnow_iso()
            a["online"] = True
            if state:
                a["state"] = {**(a.get("state") or {}), **state}
            self._save_unlocked(doc)
            return True

    def expire_heartbeat_for_test(self, actuator_id: str, age_seconds: float = 120.0) -> None:
        with self._lock:
            doc = self._load_unlocked()
            if actuator_id in doc["actuators"]:
                doc["actuators"][actuator_id]["last_heartbeat_mono"] = time.monotonic() - float(age_seconds)
                self._save_unlocked(doc)

    def command_motion(
        self,
        actuator_id_or_name: str,
        command: str,
        params: dict[str, Any] | None = None,
    ) -> ActuatorCommandResult:
        with self._lock:
            doc = self._load_unlocked()
            if doc.get("e_stop_active"):
                return ActuatorCommandResult(
                    ok=False,
                    status="ESTOP_ENGAGED",
                    detail=f"Motion refused: software E-stop is active ({doc.get('e_stop_reason')}).",
                )
            act_entry = self.get_actuator(actuator_id_or_name)
            if act_entry is None:
                return ActuatorCommandResult(
                    ok=False,
                    status="NO_HARDWARE_CONNECTED",
                    detail=f"Unknown or disconnected actuator '{actuator_id_or_name}'.",
                )

        aid = act_entry["actuator_id"]
        timeout_s = float(act_entry.get("watchdog_timeout_s") or 0.0)
        last_hb = float(act_entry.get("last_heartbeat_mono") or 0.0)
        if timeout_s > 0.0 and (time.monotonic() - last_hb) > timeout_s:
            self.trigger_estop(reason=f"watchdog_timeout:{aid}")
            return ActuatorCommandResult(
                ok=False,
                status="WATCHDOG_STALE",
                detail=f"Watchdog expired for '{aid}' (>{timeout_s:.1f}s without heartbeat); E-stop engaged.",
            )

        p = dict(params or {})
        clamped = False
        # Validate joint target range strictly before dispatch
        if "joint" in p and ("target" in p or "angle" in p):
            jname = str(p["joint"])
            val = float(p.get("target", p.get("angle")))
            bounds = (act_entry.get("joint_limits") or {}).get(jname)
            if bounds is None:
                return ActuatorCommandResult(
                    ok=False,
                    status="UNKNOWN_JOINT",
                    detail=f"Joint '{jname}' has no safety limit profile on actuator '{aid}'.",
                )
            lo, hi = float(bounds[0]), float(bounds[1])
            if val < lo or val > hi:
                return ActuatorCommandResult(
                    ok=False,
                    status="JOINT_LIMIT_EXCEEDED",
                    detail=f"Target {val} for joint '{jname}' violates safety bounds [{lo}, {hi}].",
                )

        max_vel = float(act_entry.get("max_velocity_pct") or 60.0)
        if "velocity_pct" in p:
            req_v = float(p["velocity_pct"])
            if req_v <= 0.0:
                return ActuatorCommandResult(
                    ok=False,
                    status="INVALID_VELOCITY",
                    detail="velocity_pct must be > 0.",
                )
            if req_v > max_vel:
                p["velocity_pct"] = max_vel
                p["velocity_clamped_from"] = req_v
                clamped = True

        adapter = self._adapters[act_entry["protocol"]]
        dev_view = {"device_id": aid, **act_entry}
        res = adapter.execute(dev_view, command, p)
        if not res.ok:
            with self._lock:
                doc = self._load_unlocked()
                if aid in doc["actuators"]:
                    doc["actuators"][aid]["online"] = False
                    self._save_unlocked(doc)
            return ActuatorCommandResult(
                ok=False,
                status="ACTUATOR_UNREACHABLE",
                detail=f"Actuator '{aid}' did not respond ({res.detail}).",
                clamped=clamped,
            )

        with self._lock:
            doc = self._load_unlocked()
            if aid in doc["actuators"]:
                doc["actuators"][aid]["online"] = True
                doc["actuators"][aid]["last_heartbeat_mono"] = time.monotonic()
                doc["actuators"][aid]["last_heartbeat_iso"] = _utcnow_iso()
                if res.observed_state:
                    doc["actuators"][aid]["state"] = {
                        **(doc["actuators"][aid].get("state") or {}),
                        **res.observed_state,
                    }
                self._save_unlocked(doc)

        return ActuatorCommandResult(
            ok=True,
            status="EXECUTED_CLAMPED" if clamped else "EXECUTED",
            detail=res.detail + (" [velocity clamped to safe limit]" if clamped else ""),
            observed_state=res.observed_state,
            clamped=clamped,
        )

    def status(self) -> dict[str, Any]:
        estop, reason = self.is_estop_active()
        acts = self.list_actuators()
        return {
            "e_stop_active": estop,
            "e_stop_reason": reason,
            "actuator_count": len(acts),
            "online_count": sum(1 for a in acts if a.get("online")),
        }
