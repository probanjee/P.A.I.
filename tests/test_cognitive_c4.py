"""Phase C4 tests: Physical Integration, Robotics Safety Clamps & Environmental CV."""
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

import cv2
import numpy as np
import paho.mqtt.client as mqtt
from fastapi import FastAPI
from fastapi.testclient import TestClient

PAI_DIR = Path(__file__).resolve().parent.parent
if str(PAI_DIR) not in sys.path:
    sys.path.insert(0, str(PAI_DIR))

from actions.physical_control import physical_control  # noqa: E402
from cognitive_engine.physical import engine as phys_engine_mod  # noqa: E402
from cognitive_engine.physical.engine import PhysicalEngine  # noqa: E402
from cognitive_engine.physical.models import (  # noqa: E402
    PhysicalActuatorEvent,
    PhysicalSceneObservation,
    ensure_physical_tables,
)
from cognitive_engine.physical.router import create_physical_router  # noqa: E402
from core import confirm  # noqa: E402
from core.action_loader import discover_actions  # noqa: E402
from core.security import SecurityManager  # noqa: E402
from visual_engine.config import ZeroCostViolationError, get_config  # noqa: E402
from visual_engine.db import session_scope  # noqa: E402
from visual_engine.providers.vision_qwen import QwenVLUnderstandProvider  # noqa: E402


class _FakeSecurity:
    def __init__(self, mode: str = "creator"):
        self.mode = mode


class TestPhaseC4SafetyAndActuatorBounds(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_c4_unit_"))
        self.eng = PhysicalEngine(
            actuators_path=self.tmp / "physical_actuators.json",
            sync_postgres=False,
            sync_cognition=False,
        )

    def tearDown(self):
        confirm.bind(None, None, None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_universal_estop_and_creator_confirm_gates(self):
        reg = discover_actions(PAI_DIR / "actions")
        self.assertTrue(reg.has("physical_control"))

        sm = SecurityManager()
        sm.mode = "locked"
        self.assertTrue(sm.is_tool_allowed("physical_control")[0])

        with patch.object(phys_engine_mod, "_PHYS_SINGLETON", self.eng):
            # Emergency stop executes IMMEDIATELY even when locked or normal
            for mode in ("locked", "normal", "voice_mismatch"):
                e_out = physical_control(
                    {"action": "emergency_stop", "reason": f"estop_{mode}"},
                    security_manager=_FakeSecurity(mode),
                )
                self.assertIn("[ESTOP_ENGAGED]", e_out)

            # Locked refuses non-estop operations
            self.assertIn("Access locked", physical_control({"action": "status"}, security_manager=_FakeSecurity("locked")))

            # Normal user sees status but cannot clear estop or register/move actuators
            st_norm = physical_control({"action": "status"}, security_manager=_FakeSecurity("normal"))
            self.assertIn("e_stop_active=True", st_norm)
            self.assertIn("Access denied", physical_control({"action": "clear_estop"}, security_manager=_FakeSecurity("normal")))
            self.assertIn(
                "Access denied",
                physical_control({"action": "register_actuator", "name": "arm", "protocol": "mqtt", "endpoint": "mqtt://127.0.0.1:1883"}, security_manager=_FakeSecurity("normal")),
            )

            # Creator must confirm clearing E-stop via confirm.py banner
            confirm.bind(show=lambda *a: None, hide=lambda: None, log=lambda *a: None)
            pend = physical_control({"action": "clear_estop"}, security_manager=_FakeSecurity("creator"))
            self.assertIn("[CONFIRMATION_PENDING]", pend)
            self.assertTrue(self.eng.actuators.is_estop_active()[0])

            confirm.resolve(True)
            deadline = time.time() + 2.0
            while self.eng.actuators.is_estop_active()[0] and time.time() < deadline:
                time.sleep(0.05)
            self.assertFalse(self.eng.actuators.is_estop_active()[0])

    def test_safety_clamps_joint_limits_velocity_watchdog_and_zero_cost(self):
        with self.assertRaises(ZeroCostViolationError):
            self.eng.actuators.register_actuator(
                name="Cloud Arm",
                protocol="http_rest",
                endpoint="https://robotics.cloud.example.com/move",
            )

        # Unknown hardware honestly fails
        no_hw, _ = self.eng.execute_motion("ghost_arm", "home")
        self.assertFalse(no_hw.ok)
        self.assertEqual(no_hw.status, "NO_HARDWARE_CONNECTED")

        received: list[dict] = []

        class _ArmHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(n).decode("utf-8"))
                received.append(req)
                body = json.dumps({"ok": True, "ack_cmd": req.get("command"), "velocity_pct": req.get("velocity_pct")}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _ArmHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            self.eng.actuators.register_actuator(
                actuator_id="bench_arm",
                name="Bench Arm",
                protocol="http_rest",
                endpoint=f"http://127.0.0.1:{srv.server_address[1]}",
                joint_limits={"shoulder": [-90.0, 90.0]},
                max_velocity_pct=45.0,
                watchdog_timeout_s=10.0,
            )

            # Out-of-bounds joint angle must fail BEFORE touching controller
            oob, _ = self.eng.execute_motion("bench_arm", "move_joint", {"joint": "shoulder", "target": 135.0})
            self.assertFalse(oob.ok)
            self.assertEqual(oob.status, "JOINT_LIMIT_EXCEEDED")
            self.assertEqual(len(received), 0)

            # Overspeed velocity must be clamped cleanly to max_velocity_pct=45.0
            ok_clamped, _ = self.eng.execute_motion(
                "bench_arm",
                "move_joint",
                {"joint": "shoulder", "target": 30.0, "velocity_pct": 95.0},
            )
            self.assertTrue(ok_clamped.ok)
            self.assertEqual(ok_clamped.status, "EXECUTED_CLAMPED")
            self.assertTrue(ok_clamped.clamped)
            self.assertEqual(received[-1]["velocity_pct"], 45.0)
            self.assertEqual(received[-1]["velocity_clamped_from"], 95.0)

            # Expired heartbeat triggers WATCHDOG_STALE and latches E-stop
            self.eng.actuators.expire_heartbeat_for_test("bench_arm", age_seconds=120.0)
            wd, _ = self.eng.execute_motion("bench_arm", "move_joint", {"joint": "shoulder", "target": 10.0})
            self.assertFalse(wd.ok)
            self.assertEqual(wd.status, "WATCHDOG_STALE")
            self.assertTrue(self.eng.actuators.is_estop_active()[0])
        finally:
            srv.shutdown()
            srv.server_close()


class TestPhaseC4LiveVisionMosquittoPostgres(unittest.TestCase):
    def test_opencv_motion_live_qwenvl_mosquitto_and_postgres_audit(self):
        # Confirm Mosquitto & Ollama reachable locally
        with socket.create_connection(("127.0.0.1", 1883), timeout=3.0):
            pass
        vlm_health = QwenVLUnderstandProvider().health()
        self.assertTrue(vlm_health.get("ok"), f"Ollama qwen2.5vl required for live C4 test: {vlm_health}")

        cfg = get_config()
        self.assertTrue(ensure_physical_tables(cfg.postgres_url))

        tmp = Path(tempfile.mkdtemp(prefix="pai_c4_live_"))
        tag = f"c4-{uuid.uuid4().hex[:8]}"
        aid = f"arm_{tag.replace('-', '_')}"
        cmd_topic = f"pai/phys/{tag}/cmd"

        # Generate two clean synthetic workspace frames showing clear displaced object motion
        frame_a = tmp / "frame_a.png"
        frame_b = tmp / "frame_b.png"
        img_a = np.full((320, 480, 3), 240, dtype=np.uint8)
        cv2.rectangle(img_a, (60, 120), (140, 210), (30, 80, 200), -1)
        cv2.imwrite(str(frame_a), img_a)

        img_b = np.full((320, 480, 3), 240, dtype=np.uint8)
        cv2.rectangle(img_b, (280, 100), (380, 220), (30, 80, 200), -1)
        cv2.circle(img_b, (150, 90), 28, (20, 150, 40), -1)
        cv2.imwrite(str(frame_b), img_b)

        # Connect simulated actuator listener to real Docker Mosquitto
        rx_ready = threading.Event()
        estop_rx = threading.Event()
        rx_cmds: list[dict] = []
        rx_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)

        def _on_conn(_c, _u, _f, rc, _p=None):
            if getattr(rc, "value", 0) == 0:
                rx_client.subscribe(cmd_topic, qos=1)
                rx_ready.set()

        def _on_msg(_c, _u, msg):
            data = json.loads(msg.payload.decode("utf-8"))
            rx_cmds.append(data)
            if data.get("command") == "emergency_stop":
                estop_rx.set()

        rx_client.on_connect = _on_conn
        rx_client.on_message = _on_msg
        rx_client.connect("127.0.0.1", 1883, keepalive=15)
        rx_client.loop_start()

        eng = PhysicalEngine(
            actuators_path=tmp / "actuators.json",
            database_url=cfg.postgres_url,
            sync_postgres=True,
            sync_cognition=False,
        )

        obs_id = None
        try:
            # 1) OpenCV motion + contours + live Qwen2.5-VL 3B scene understanding + Postgres row
            obs = eng.analyze_scene(
                frame_b,
                source="bench_cam",
                prev_image_path=frame_a,
                use_vlm=True,
                use_sam2=False,
                question="Describe visible geometric shapes and colors in this workspace image.",
                output_dir=tmp / "vis",
                security_mode="creator",
            )
            obs_id = obs["id"]
            self.assertEqual(obs["width"], 480)
            self.assertGreater(obs["motion_score"], 0.05)
            self.assertGreaterEqual(obs["region_count"], 2)
            self.assertIsNotNone(obs["annotated_path"])
            self.assertTrue(Path(obs["annotated_path"]).is_file())
            self.assertTrue(obs["vlm_summary"])

            # 2) Live Mosquitto robotics command + router /estop + Postgres event audit
            self.assertTrue(rx_ready.wait(3.0))
            eng.actuators.register_actuator(
                actuator_id=aid,
                name="Workshop Arm",
                protocol="mqtt",
                endpoint="mqtt://127.0.0.1:1883",
                command_topic=cmd_topic,
                joint_limits={"base": [-180.0, 180.0]},
                max_velocity_pct=50.0,
            )
            mv_res, _ = eng.execute_motion(
                aid,
                "move_joint",
                {"joint": "base", "target": 25.0, "velocity_pct": 35.0},
                security_mode="creator",
            )
            self.assertTrue(mv_res.ok, mv_res.detail)

            sec = _FakeSecurity("normal")
            app = FastAPI()
            app.include_router(
                create_physical_router(
                    is_user_authorized=lambda _r: True,
                    security_manager_fn=lambda: sec,
                )
            )
            tc = TestClient(app)
            with patch.object(phys_engine_mod, "_PHYS_SINGLETON", eng):
                self.assertEqual(tc.get("/api/cognitive/physical/actuators").status_code, 403)
                # Even normal session can fire /estop immediately
                r_stop = tc.post("/api/cognitive/physical/estop?reason=live_c4_test")
                self.assertEqual(r_stop.status_code, 200)
                self.assertTrue(r_stop.json()["e_stop_active"])

            self.assertTrue(estop_rx.wait(3.0))
            blocked, _ = eng.execute_motion(aid, "move_joint", {"joint": "base", "target": 0.0})
            self.assertFalse(blocked.ok)
            self.assertEqual(blocked.status, "ESTOP_ENGAGED")

            with session_scope(cfg.postgres_url) as db:
                self.assertIsNotNone(db.get(PhysicalSceneObservation, obs_id))
                evs = db.query(PhysicalActuatorEvent).filter(
                    PhysicalActuatorEvent.actuator_id.in_([aid, "__all__"])
                ).all()
                self.assertGreaterEqual(len(evs), 3)
        finally:
            try:
                rx_client.loop_stop()
                rx_client.disconnect()
            except Exception:
                pass
            with session_scope(cfg.postgres_url) as db:
                if obs_id is not None:
                    r = db.get(PhysicalSceneObservation, obs_id)
                    if r is not None:
                        db.delete(r)
                for ev in db.query(PhysicalActuatorEvent).filter(
                    PhysicalActuatorEvent.actuator_id.in_([aid, "__all__"])
                ).all():
                    db.delete(ev)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
