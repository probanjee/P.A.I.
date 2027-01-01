"""Protocol adapters for local MQTT, LAN HTTP/REST devices, and Wake-on-LAN."""
from __future__ import annotations

import json
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import paho.mqtt.client as mqtt

from visual_engine.config import (
    ZeroCostViolationError,
    assert_zero_cost,
    is_local_or_lan_host,
)

_FORBIDDEN_CLOUD_IOT = frozenset({
    "aws_iot",
    "azure_iot",
    "tuya_cloud",
    "smartthings_cloud",
    "google_home_cloud",
    "alexa_cloud",
    "adafruit_io",
    "blynk_cloud",
})

_MAC_CLEAN_RE = re.compile(r"[^0-9a-fA-F]")


@dataclass
class IoTExecutionResult:
    ok: bool
    status: str
    detail: str
    observed_state: dict[str, Any] = field(default_factory=dict)


def assert_iot_endpoint_allowed(protocol: str, endpoint: str, *, provider_id: str = "") -> None:
    """Enforce ZERO_COST_MODE and local/LAN-only host rules across all IoT protocols."""
    proto = (protocol or "").strip().lower()
    ep = (endpoint or "").strip()
    pid = (provider_id or f"iot_{proto}").strip().lower()

    if any(bad in pid for bad in _FORBIDDEN_CLOUD_IOT) or any(bad in ep.lower() for bad in _FORBIDDEN_CLOUD_IOT):
        raise ZeroCostViolationError(f"ZERO_COST_MODE rejects cloud IoT provider or endpoint '{endpoint}'.")

    if proto == "wol":
        return

    if not ep:
        raise ValueError("IoT endpoint cannot be empty.")

    if "://" in ep:
        parsed = urlparse(ep)
        host = parsed.hostname or ""
        check_url = f"http://{host}" if parsed.scheme in ("mqtt", "mqtts", "tcp") else ep
        assert_zero_cost(pid, check_url)
        if not is_local_or_lan_host(host):
            raise ZeroCostViolationError(
                f"IoT endpoint '{endpoint}' targets non-local host '{host}' and is blocked under ZERO_COST_MODE."
            )
    else:
        host = ep.split("/", 1)[0].split(":", 1)[0]
        if not is_local_or_lan_host(host):
            raise ZeroCostViolationError(
                f"IoT host '{host}' is outside loopback/RFC1918 LAN and is blocked under ZERO_COST_MODE."
            )


def parse_mqtt_endpoint(endpoint: str, default_topic: str = "") -> tuple[str, int, str]:
    """Extract (host, port, topic_prefix) from mqtt://host:port/topic or host:port."""
    ep = (endpoint or "").strip()
    if "://" not in ep:
        ep = f"mqtt://{ep}"
    parsed = urlparse(ep)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 1883
    path_topic = parsed.path.lstrip("/")
    topic = default_topic.strip("/") or path_topic
    return host, int(port), topic


def parse_mac_address(mac: str) -> bytes:
    """Validate IEEE 802 MAC string and return 6 raw bytes."""
    cleaned = _MAC_CLEAN_RE.sub("", mac or "")
    if len(cleaned) != 12:
        raise ValueError(f"Invalid MAC address '{mac}' (expected 12 hex digits).")
    return bytes.fromhex(cleaned)


def build_wol_magic_packet(mac: str) -> bytes:
    """Build standard 102-byte Wake-on-LAN L2 magic frame."""
    mac_bytes = parse_mac_address(mac)
    return b"\xff" * 6 + mac_bytes * 16


class BaseIoTAdapter:
    protocol_name: str = "base"

    def health(self, device: dict[str, Any]) -> tuple[bool, str]:
        raise NotImplementedError

    def query_state(self, device: dict[str, Any]) -> IoTExecutionResult:
        raise NotImplementedError

    def execute(
        self,
        device: dict[str, Any],
        command: str,
        params: dict[str, Any] | None = None,
    ) -> IoTExecutionResult:
        raise NotImplementedError


class MqttIoTAdapter(BaseIoTAdapter):
    """Real paho-mqtt 2.1.0 adapter for local/LAN MQTT brokers (e.g. Mosquitto)."""

    protocol_name = "mqtt"

    def __init__(self, timeout_s: float = 3.0, ack_wait_s: float = 0.6):
        self.timeout_s = max(0.5, float(timeout_s))
        self.ack_wait_s = max(0.05, float(ack_wait_s))

    def _connect_client(self, host: str, port: int, on_msg=None) -> tuple[mqtt.Client, threading.Event]:
        connected = threading.Event()
        conn_err: list[str] = []
        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)

        def _on_connect(_client, _userdata, _flags, reason_code, _properties=None):
            if getattr(reason_code, "is_failure", False) or int(getattr(reason_code, "value", 0) or 0) != 0:
                conn_err.append(str(reason_code))
            else:
                connected.set()

        client.on_connect = _on_connect
        if on_msg is not None:
            client.on_message = on_msg
        client.connect(host, port, keepalive=15)
        client.loop_start()
        if not connected.wait(self.timeout_s):
            client.loop_stop()
            try:
                client.disconnect()
            except Exception:
                pass
            detail = conn_err[0] if conn_err else f"Timed out connecting to MQTT broker {host}:{port}"
            raise ConnectionError(detail)
        return client, connected

    def health(self, device: dict[str, Any]) -> tuple[bool, str]:
        try:
            assert_iot_endpoint_allowed("mqtt", device.get("endpoint", ""))
            host, port, _ = parse_mqtt_endpoint(device.get("endpoint", ""))
            with socket.create_connection((host, port), timeout=min(self.timeout_s, 1.5)):
                return True, f"MQTT reachable at {host}:{port}"
        except Exception as exc:
            return False, f"BROKER_OFFLINE: {exc}"

    def query_state(self, device: dict[str, Any]) -> IoTExecutionResult:
        try:
            assert_iot_endpoint_allowed("mqtt", device.get("endpoint", ""))
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="ZERO_COST_BLOCKED", detail=str(exc))

        host, port, base_topic = parse_mqtt_endpoint(device.get("endpoint", ""))
        telem_topic = (device.get("telemetry_topic") or (f"{base_topic}/state" if base_topic else "")).strip()
        if not telem_topic:
            ok, msg = self.health(device)
            return IoTExecutionResult(
                ok=ok,
                status="ONLINE" if ok else "BROKER_OFFLINE",
                detail=msg,
                observed_state=dict(device.get("state") or {}) if ok else {},
            )

        got = threading.Event()
        payload_box: list[dict[str, Any]] = []

        def _on_message(_client, _userdata, msg):
            raw = msg.payload.decode("utf-8", errors="replace").strip()
            try:
                parsed = json.loads(raw)
                payload_box.append(parsed if isinstance(parsed, dict) else {"value": parsed})
            except Exception:
                payload_box.append({"raw": raw})
            got.set()

        client = None
        try:
            client, _ = self._connect_client(host, port, on_msg=_on_message)
            client.subscribe(telem_topic, qos=1)
            got.wait(self.ack_wait_s)
            if payload_box:
                return IoTExecutionResult(
                    ok=True,
                    status="TELEMETRY_OK",
                    detail=f"Received MQTT telemetry on '{telem_topic}' from {host}:{port}.",
                    observed_state=payload_box[-1],
                )
            return IoTExecutionResult(
                ok=True,
                status="NO_RETAINED_TELEMETRY",
                detail=f"Connected to {host}:{port}, subscribed '{telem_topic}', no retained telemetry published yet.",
                observed_state={},
            )
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="BROKER_OFFLINE", detail=f"MQTT telemetry unavailable: {exc}")
        finally:
            if client is not None:
                try:
                    client.loop_stop()
                    client.disconnect()
                except Exception:
                    pass

    def execute(
        self,
        device: dict[str, Any],
        command: str,
        params: dict[str, Any] | None = None,
    ) -> IoTExecutionResult:
        try:
            assert_iot_endpoint_allowed("mqtt", device.get("endpoint", ""))
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="ZERO_COST_BLOCKED", detail=str(exc))

        host, port, base_topic = parse_mqtt_endpoint(device.get("endpoint", ""))
        dev_id = device.get("device_id", "device")
        cmd_topic = (device.get("command_topic") or (f"{base_topic}/set" if base_topic else f"pai/iot/{dev_id}/set")).strip()
        telem_topic = (device.get("telemetry_topic") or "").strip()

        ack_event = threading.Event()
        ack_payloads: list[dict[str, Any]] = []

        def _on_message(_client, _userdata, msg):
            raw = msg.payload.decode("utf-8", errors="replace").strip()
            try:
                parsed = json.loads(raw)
                ack_payloads.append(parsed if isinstance(parsed, dict) else {"value": parsed})
            except Exception:
                ack_payloads.append({"raw": raw})
            ack_event.set()

        client = None
        try:
            client, _ = self._connect_client(host, port, on_msg=_on_message if telem_topic else None)
            if telem_topic:
                client.subscribe(telem_topic, qos=1)
                time.sleep(0.05)

            body = {"command": command, **dict(params or {})}
            info = client.publish(cmd_topic, json.dumps(body), qos=1)
            info.wait_for_publish(timeout=self.timeout_s)

            if telem_topic:
                ack_event.wait(self.ack_wait_s)

            observed = ack_payloads[-1] if ack_payloads else {"last_command": command, **dict(params or {})}
            return IoTExecutionResult(
                ok=True,
                status="MQTT_PUBLISHED",
                detail=f"Published QoS-1 '{command}' to MQTT '{cmd_topic}' ({host}:{port}).",
                observed_state=observed,
            )
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="BROKER_OFFLINE", detail=f"MQTT publish failed: {exc}")
        finally:
            if client is not None:
                try:
                    client.loop_stop()
                    client.disconnect()
                except Exception:
                    pass


class HttpRestIoTAdapter(BaseIoTAdapter):
    """Local HTTP/REST adapter for LAN devices (Shelly, Tasmota, ESPHome, Home Assistant)."""

    protocol_name = "http_rest"

    def __init__(self, timeout_s: float = 3.0):
        self.timeout_s = max(0.5, float(timeout_s))

    def _build_url(self, base: str, suffix: str) -> str:
        b = (base or "").strip()
        if "://" not in b:
            b = f"http://{b}"
        s = (suffix or "").strip()
        if not s:
            return b
        if "://" in s:
            return s
        return urljoin(b.rstrip("/") + "/", s.lstrip("/"))

    def health(self, device: dict[str, Any]) -> tuple[bool, str]:
        try:
            url = self._build_url(device.get("endpoint", ""), "")
            assert_iot_endpoint_allowed("http_rest", url)
            parsed = urlparse(url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            with socket.create_connection((host, port), timeout=min(self.timeout_s, 1.5)):
                return True, f"HTTP device socket reachable at {host}:{port}"
        except Exception as exc:
            return False, f"DEVICE_UNREACHABLE: {exc}"

    def query_state(self, device: dict[str, Any]) -> IoTExecutionResult:
        try:
            url = self._build_url(device.get("endpoint", ""), device.get("telemetry_topic", ""))
            assert_iot_endpoint_allowed("http_rest", url)
            with httpx.Client(timeout=self.timeout_s) as client:
                resp = client.get(url)
                resp.raise_for_status()
                try:
                    data = resp.json()
                    obs = data if isinstance(data, dict) else {"value": data}
                except Exception:
                    obs = {"raw": resp.text[:400]}
            return IoTExecutionResult(
                ok=True,
                status="TELEMETRY_OK",
                detail=f"HTTP {resp.status_code} telemetry from {url}.",
                observed_state=obs,
            )
        except ZeroCostViolationError as exc:
            return IoTExecutionResult(ok=False, status="ZERO_COST_BLOCKED", detail=str(exc))
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="DEVICE_UNREACHABLE", detail=f"HTTP telemetry failed: {exc}")

    def execute(
        self,
        device: dict[str, Any],
        command: str,
        params: dict[str, Any] | None = None,
    ) -> IoTExecutionResult:
        p = dict(params or {})
        method = str(p.pop("http_method", "POST")).strip().upper()
        if method not in ("POST", "PUT", "GET"):
            method = "POST"
        try:
            url = self._build_url(device.get("endpoint", ""), device.get("command_topic", ""))
            assert_iot_endpoint_allowed("http_rest", url)
            payload = {"command": command, **p}
            with httpx.Client(timeout=self.timeout_s) as client:
                if method == "GET":
                    resp = client.get(url, params=payload)
                elif method == "PUT":
                    resp = client.put(url, json=payload)
                else:
                    resp = client.post(url, json=payload)
                resp.raise_for_status()
                try:
                    data = resp.json()
                    obs = data if isinstance(data, dict) else {"value": data}
                except Exception:
                    obs = {"raw": resp.text[:400], "command": command}
            return IoTExecutionResult(
                ok=True,
                status="HTTP_OK",
                detail=f"HTTP {method} {resp.status_code} to {url}.",
                observed_state=obs,
            )
        except ZeroCostViolationError as exc:
            return IoTExecutionResult(ok=False, status="ZERO_COST_BLOCKED", detail=str(exc))
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="DEVICE_UNREACHABLE", detail=f"HTTP command failed: {exc}")


class WakeOnLanAdapter(BaseIoTAdapter):
    """LAN Layer-2 UDP magic packet adapter (no cloud relays)."""

    protocol_name = "wol"

    def health(self, device: dict[str, Any]) -> tuple[bool, str]:
        try:
            parse_mac_address(device.get("endpoint", ""))
            return True, "MAC address valid for local WOL broadcast."
        except Exception as exc:
            return False, f"INVALID_MAC: {exc}"

    def query_state(self, device: dict[str, Any]) -> IoTExecutionResult:
        ok, detail = self.health(device)
        return IoTExecutionResult(
            ok=ok,
            status="WOL_READY" if ok else "INVALID_MAC",
            detail=detail,
            observed_state={"mac": device.get("endpoint", ""), "passive": True},
        )

    def execute(
        self,
        device: dict[str, Any],
        command: str,
        params: dict[str, Any] | None = None,
    ) -> IoTExecutionResult:
        p = dict(params or {})
        mac = str(p.get("mac") or device.get("endpoint") or "").strip()
        bcast = str(p.get("broadcast_ip") or device.get("command_topic") or "255.255.255.255").strip()
        port = int(p.get("port") or 9)

        if bcast != "255.255.255.255" and not is_local_or_lan_host(bcast):
            return IoTExecutionResult(
                ok=False,
                status="ZERO_COST_BLOCKED",
                detail=f"WOL broadcast target '{bcast}' must be loopback/RFC1918 LAN or 255.255.255.255.",
            )

        try:
            frame = build_wol_magic_packet(mac)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sent = sock.sendto(frame, (bcast, port))
            return IoTExecutionResult(
                ok=sent == len(frame),
                status="WOL_SENT" if sent == len(frame) else "WOL_PARTIAL",
                detail=f"Sent {sent}-byte WOL magic packet for MAC {mac} via {bcast}:{port}.",
                observed_state={"mac": mac, "broadcast_ip": bcast, "port": port, "packet_bytes": sent},
            )
        except Exception as exc:
            return IoTExecutionResult(ok=False, status="WOL_FAILED", detail=f"Wake-on-LAN failed: {exc}")
