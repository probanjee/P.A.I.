"""Phase C2 tests: Ubiquitous Control & IoT Hub (MQTT, HTTP/REST, WOL, Creator + confirm gates)."""
from __future__ import annotations

import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import paho.mqtt.client as mqtt
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

PAI_DIR = Path(__file__).resolve().parent.parent
if str(PAI_DIR) not in sys.path:
    sys.path.insert(0, str(PAI_DIR))

from actions.iot_hub import TOOL as IOT_TOOL, iot_hub  # noqa: E402
from cognitive_engine.iot import hub as iot_hub_mod  # noqa: E402
from cognitive_engine.iot.adapters import (  # noqa: E402
    HttpRestIoTAdapter,
    WakeOnLanAdapter,
    assert_iot_endpoint_allowed,
    build_wol_magic_packet,
)
from cognitive_engine.iot.hub import IoTHubManager  # noqa: E402
from cognitive_engine.iot.models import IoTCommandLog, IoTDevice, ensure_iot_tables  # noqa: E402
from cognitive_engine.iot.router import create_iot_router  # noqa: E402
from core import confirm  # noqa: E402
from core.action_loader import discover_actions  # noqa: E402
from core.security import CREATOR_ONLY_TOOLS, SecurityManager  # noqa: E402
from visual_engine.config import ZeroCostViolationError, get_config  # noqa: E402
from visual_engine.db import session_scope  # noqa: E402


class _FakeSecurity:
    def __init__(self, mode: str = "creator"):
        self.mode = mode
        self.user_label = "Prosun" if mode == "creator" else "Guest"


class TestPhaseC2IoTSecurityAndAdapters(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_c2_unit_"))
        self.hub = IoTHubManager(
            devices_path=self.tmp / "iot_devices.json",
            sync_postgres=False,
            sync_cognition=False,
            mqtt_timeout_s=1.5,
            http_timeout_s=2.0,
        )

    def tearDown(self):
        confirm.bind(None, None, None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_creator_security_tier_and_action_discovery(self):
        self.assertIn("iot_hub", CREATOR_ONLY_TOOLS)
        self.assertEqual(IOT_TOOL["security_tier"], "creator")

        reg = discover_actions(PAI_DIR / "actions")
        self.assertTrue(reg.has("iot_hub"))

        sm = SecurityManager()
        sm.mode = "normal"
        allowed, reason = sm.is_tool_allowed("iot_hub")
        self.assertFalse(allowed)
        self.assertIn("Creator", reason)

        for blocked_mode in ("normal", "locked", "creator_pending_voice", "voice_mismatch"):
            out = iot_hub({"action": "status"}, security_manager=_FakeSecurity(blocked_mode))
            self.assertIn("Access denied", out)

        with patch.object(iot_hub_mod, "_HUB_SINGLETON", self.hub):
            ok_out = iot_hub({"action": "status"}, security_manager=_FakeSecurity("creator"))
            self.assertIn("IoT Hub active", ok_out)

    def test_zero_cost_blocks_cloud_iot_endpoints_and_honest_offline_status(self):
        for bad_proto, bad_ep in (
            ("mqtt", "mqtt://broker.hivemq.com:1883/test"),
            ("http_rest", "https://openapi.tuyaus.com/v1.0/devices"),
            ("http_rest", "http://127.0.0.1:8000/aws_iot/relay"),
        ):
            with self.assertRaises(ZeroCostViolationError):
                assert_iot_endpoint_allowed(bad_proto, bad_ep)
            with self.assertRaises(ZeroCostViolationError):
                self.hub.register_device(
                    name="Cloud Device",
                    protocol=bad_proto,
                    endpoint=bad_ep,
                )

        # Unreachable local ports must honestly fail and keep online=False
        self.hub.register_device(
            device_id="dead_mqtt",
            name="Offline MQTT Plug",
            protocol="mqtt",
            endpoint="mqtt://127.0.0.1:18999/lab/plug",
        )
        m_res = self.hub.execute_command("dead_mqtt", "turn_on")
        self.assertFalse(m_res.ok)
        self.assertEqual(m_res.status, "BROKER_OFFLINE")
        self.assertFalse(self.hub.get_device("dead_mqtt")["online"])

        self.hub.register_device(
            device_id="dead_http",
            name="Offline HTTP Strip",
            protocol="http_rest",
            endpoint="http://127.0.0.1:18998",
        )
        h_res = self.hub.query_telemetry("dead_http")
        self.assertFalse(h_res.ok)
        self.assertEqual(h_res.status, "DEVICE_UNREACHABLE")

    def test_local_http_rest_adapter_and_wol_magic_packet(self):
        state = {"power": "OFF", "brightness": 40}

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(state).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(n).decode("utf-8"))
                if req.get("command") == "turn_on":
                    state["power"] = "ON"
                if "brightness" in req:
                    state["brightness"] = int(req["brightness"])
                body = json.dumps(state).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            self.hub.register_device(
                device_id="desk_lamp",
                name="Desk Lamp",
                room="studio",
                device_type="light",
                protocol="http_rest",
                endpoint=f"http://127.0.0.1:{port}",
                command_topic="/cm",
                telemetry_topic="/state",
            )
            t1 = self.hub.query_telemetry("desk_lamp")
            self.assertTrue(t1.ok)
            self.assertEqual(t1.observed_state["power"], "OFF")

            with patch.object(iot_hub_mod, "_HUB_SINGLETON", self.hub):
                ctrl = iot_hub(
                    {
                        "action": "control",
                        "device_id": "desk_lamp",
                        "command": "turn_on",
                        "command_params": '{"brightness": 85}',
                    },
                    security_manager=_FakeSecurity("creator"),
                )
            self.assertIn("[HTTP_OK]", ctrl)
            self.assertEqual(state["power"], "ON")
            self.assertEqual(state["brightness"], 85)
            self.assertTrue(self.hub.get_device("desk_lamp")["online"])
        finally:
            srv.shutdown()
            srv.server_close()

        # Verify WOL 102-byte UDP magic frame locally
        frame = build_wol_magic_packet("AA:BB:CC:11:22:33")
        self.assertEqual(len(frame), 102)
        self.assertEqual(frame[:6], b"\xff" * 6)
        self.assertEqual(frame[6:], bytes.fromhex("AABBCC112233") * 16)

        udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp_srv.bind(("127.0.0.1", 0))
        udp_srv.settimeout(2.0)
        try:
            wol_port = udp_srv.getsockname()[1]
            wol = WakeOnLanAdapter()
            wres = wol.execute(
                {"endpoint": "AA-BB-CC-11-22-33"},
                "wake",
                {"broadcast_ip": "127.0.0.1", "port": wol_port},
            )
            self.assertTrue(wres.ok)
            pkt, _ = udp_srv.recvfrom(256)
            self.assertEqual(pkt, frame)
        finally:
            udp_srv.close()

    def test_confirm_gate_blocks_sensitive_actuation_until_hud_confirmed(self):
        executed_calls = []

        class _HookedHttp(HttpRestIoTAdapter):
            def execute(self, device, command, params=None):
                executed_calls.append((device["device_id"], command, params))
                return super().execute(device, command, params)

        shown: list[tuple[str, str]] = []
        logs: list[str] = []
        confirm.bind(
            show=lambda title, detail: shown.append((title, detail)),
            hide=lambda: None,
            log=lambda msg: logs.append(msg),
        )

        # Register sensitive lock device pointing at a local HTTP test server
        door_state = {"locked": True}

        class _LockHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(n).decode("utf-8"))
                door_state["locked"] = (req.get("command") != "unlock")
                body = json.dumps(door_state).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _LockHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            self.hub._adapters["http_rest"] = _HookedHttp()
            self.hub.register_device(
                device_id="lab_door",
                name="Lab Door Lock",
                device_type="lock",
                protocol="http_rest",
                endpoint=f"http://127.0.0.1:{srv.server_address[1]}",
            )
            with patch.object(iot_hub_mod, "_HUB_SINGLETON", self.hub):
                pending = iot_hub(
                    {"action": "control", "device_id": "lab_door", "command": "unlock"},
                    security_manager=_FakeSecurity("creator"),
                )
                self.assertIn("[CONFIRMATION_PENDING]", pending)
                self.assertEqual(len(executed_calls), 0)
                self.assertTrue(door_state["locked"])

                # Cancel first -> stays locked
                confirm.resolve(False)
                time.sleep(0.1)
                self.assertTrue(door_state["locked"])
                self.assertEqual(len(executed_calls), 0)

                # Re-request & approve -> executes unlock
                pending2 = iot_hub(
                    {"action": "control", "device_id": "lab_door", "command": "unlock"},
                    security_manager=_FakeSecurity("creator"),
                )
                self.assertIn("[CONFIRMATION_PENDING]", pending2)
                confirm.resolve(True)

                deadline = time.time() + 2.0
                while door_state["locked"] and time.time() < deadline:
                    time.sleep(0.05)

                self.assertFalse(door_state["locked"])
                self.assertEqual(len(executed_calls), 1)
        finally:
            srv.shutdown()
            srv.server_close()


class TestPhaseC2LiveMosquittoPostgresAndRouter(unittest.TestCase):
    def test_real_mosquitto_pubsub_postgres_persistence_and_router(self):
        # Confirm local Mosquitto container is reachable on 127.0.0.1:1883
        with socket.create_connection(("127.0.0.1", 1883), timeout=3.0):
            pass

        cfg = get_config()
        self.assertTrue(ensure_iot_tables(cfg.postgres_url))

        tmp = Path(tempfile.mkdtemp(prefix="pai_c2_mqtt_"))
        tag = f"c2-{uuid.uuid4().hex[:8]}"
        dev_id = f"mqtt_lamp_{tag.replace('-', '_')}"
        cmd_topic = f"pai/test/{tag}/set"
        telem_topic = f"pai/test/{tag}/state"

        # Start simulated local ESP/Tasmota responder connected to real Mosquitto
        responder_ready = threading.Event()
        responder_msgs: list[dict] = []

        resp_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)

        def _on_resp_connect(_c, _u, _f, rc, _props=None):
            if getattr(rc, "value", 0) == 0:
                resp_client.subscribe(cmd_topic, qos=1)
                responder_ready.set()

        def _on_resp_msg(_c, _u, msg):
            data = json.loads(msg.payload.decode("utf-8"))
            responder_msgs.append(data)
            echoed = {
                "power": "ON" if data.get("command") == "turn_on" else "OFF",
                "brightness": data.get("brightness", 100),
            }
            resp_client.publish(telem_topic, json.dumps(echoed), qos=1, retain=True)

        resp_client.on_connect = _on_resp_connect
        resp_client.on_message = _on_resp_msg
        resp_client.connect("127.0.0.1", 1883, keepalive=15)
        resp_client.loop_start()

        hub = IoTHubManager(
            devices_path=tmp / "iot_devices.json",
            database_url=cfg.postgres_url,
            sync_postgres=True,
            sync_cognition=False,
        )

        try:
            self.assertTrue(responder_ready.wait(3.0))
            hub.register_device(
                device_id=dev_id,
                name="Bench LED Strip",
                room="lab",
                device_type="light",
                protocol="mqtt",
                endpoint="mqtt://127.0.0.1:1883",
                command_topic=cmd_topic,
                telemetry_topic=telem_topic,
                capabilities=["turn_on", "turn_off", "brightness"],
            )

            res = hub.execute_command(
                dev_id,
                "turn_on",
                {"brightness": 72},
                security_mode="creator",
            )
            self.assertTrue(res.ok, res.detail)
            self.assertEqual(res.status, "MQTT_PUBLISHED")
            self.assertEqual(res.observed_state.get("power"), "ON")
            self.assertEqual(res.observed_state.get("brightness"), 72)
            self.assertGreaterEqual(len(responder_msgs), 1)

            # Verify PostgreSQL device + command log rows
            with session_scope(cfg.postgres_url) as db:
                row = db.get(IoTDevice, dev_id)
                self.assertIsNotNone(row)
                self.assertTrue(row.online)
                self.assertEqual(row.state_json.get("brightness"), 72)

                logs = db.query(IoTCommandLog).filter(IoTCommandLog.device_id == dev_id).all()
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0].outcome, "executed")

            # Verify FastAPI router authorization & live response
            sec = _FakeSecurity("normal")
            auth_flag = {"ok": True}
            app = FastAPI()
            app.include_router(
                create_iot_router(
                    is_user_authorized=lambda _r: auth_flag["ok"],
                    security_manager_fn=lambda: sec,
                )
            )
            tc = TestClient(app)
            with patch.object(iot_hub_mod, "_HUB_SINGLETON", hub):
                self.assertEqual(tc.get("/api/cognitive/iot/status").status_code, 403)
                sec.mode = "creator"
                r_st = tc.get("/api/cognitive/iot/status")
                self.assertEqual(r_st.status_code, 200)
                self.assertEqual(r_st.json()["device_count"], 1)
                r_telem = tc.post(f"/api/cognitive/iot/devices/{dev_id}/telemetry")
                self.assertEqual(r_telem.status_code, 200)
                self.assertTrue(r_telem.json()["ok"])
                auth_flag["ok"] = False
                self.assertEqual(tc.get("/api/cognitive/iot/status").status_code, 401)
        finally:
            try:
                resp_client.publish(telem_topic, "", qos=1, retain=True)
                resp_client.loop_stop()
                resp_client.disconnect()
            except Exception:
                pass
            with session_scope(cfg.postgres_url) as db:
                row = db.get(IoTDevice, dev_id)
                if row is not None:
                    db.delete(row)
                for lrow in db.query(IoTCommandLog).filter(IoTCommandLog.device_id == dev_id).all():
                    db.delete(lrow)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
