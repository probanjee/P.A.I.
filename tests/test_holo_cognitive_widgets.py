"""Tests for Native PyQt6 Holographic Widgets (Zero HTML / Zero Localhost UI)."""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PyQt6.QtWidgets import QApplication

PAI_DIR = Path(__file__).resolve().parent.parent
if str(PAI_DIR) not in sys.path:
    sys.path.insert(0, str(PAI_DIR))

import actions.holo_studio as holo_studio_act  # noqa: E402
import actions.visual_intelligence as visual_intel_act  # noqa: E402
from cognitive_engine.cognition import PerpetualCognitionService  # noqa: E402
from cognitive_engine.iot.hub import IoTHubManager  # noqa: E402
from cognitive_engine.physical.engine import PhysicalEngine  # noqa: E402
from cognitive_engine.tactical.engine import TacticalEngine  # noqa: E402
from core import confirm  # noqa: E402
from core.holo_3d_viewer import HoloImageStudioWidget, load_3d_mesh_arrays  # noqa: E402
from core.holo_cognitive_widget import HoloSovereignWidget  # noqa: E402
from core.security import SecurityManager  # noqa: E402


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_test_glb(path: Path) -> None:
    """Create a valid minimal 2-component glTF 2.0 binary (.glb) file."""
    # Component 0 triangle + Component 1 triangle
    verts = np.asarray(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 0.0, 1.0],
            [0.5, 1.0, 1.0],
        ],
        dtype="<f4",
    ).tobytes()
    bin_pad = (-len(verts)) % 4
    bin_chunk = verts + (b"\x00" * bin_pad)

    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 36},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
        ],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0}},
                    {"attributes": {"POSITION": 1}},
                ]
            }
        ],
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    j_pad = (-len(json_bytes)) % 4
    json_chunk = json_bytes + (b" " * j_pad)

    total_len = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    header = struct.pack("<III", 0x46546C67, 2, total_len)
    c0 = struct.pack("<II", len(json_chunk), 0x4E4F534A) + json_chunk
    c1 = struct.pack("<II", len(bin_chunk), 0x004E4942) + bin_chunk
    path.write_bytes(header + c0 + c1)


def _write_test_stl(path: Path) -> None:
    """Write a minimal valid binary STL single-triangle mesh."""
    hdr = b"PAI Binary STL Test".ljust(80, b"\x00")
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
    path.write_bytes(hdr + struct.pack("<I", 1) + tri)


class _DummyPlayer:
    def __init__(self):
        self.opened_studio: list[str] = []
        self.opened_sov: list[str] = []
        self.refreshed_sov: list[str] = []

    def open_holo_studio(self, image_path: str = "", generate_prompt: str = "") -> None:
        self.opened_studio.append(str(image_path))

    def open_sovereign_deck(self, tab: str = "cognition") -> None:
        self.opened_sov.append(tab)

    def refresh_sovereign_deck(self, tab: str = "") -> None:
        self.refreshed_sov.append(tab)


class TestNativeHoloStudioAndMeshes(unittest.TestCase):
    def setUp(self):
        self.app = _get_qapp()
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_holo_mesh_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_no_web_browser_or_html_workspace_launches(self):
        self.assertFalse(hasattr(holo_studio_act, "webbrowser"))
        self.assertFalse(hasattr(visual_intel_act, "webbrowser"))

        pl = _DummyPlayer()
        out1 = holo_studio_act.holo_studio({"action": "open_workspace"}, player=pl)
        out2 = visual_intel_act.visual_intelligence({"action": "open_workspace", "request": "open"}, player=pl)
        self.assertIn("native 3D Holographic Studio", out1)
        self.assertIn("native 3D Holographic Studio", out2)
        self.assertEqual(len(pl.opened_studio), 2)

        studio = HoloImageStudioWidget()
        try:
            self.assertFalse(hasattr(studio, "_open_web_workspace"))
            self.assertGreaterEqual(studio._op_combo.count(), 7)
        finally:
            studio.close()

    def test_native_glb_obj_stl_loading_and_offscreen_render(self):
        glb = self.tmp / "two_part.glb"
        obj = self.tmp / "pyramid.obj"
        stl = self.tmp / "tri.stl"
        _write_test_glb(glb)
        _write_test_stl(stl)
        obj.write_text(
            "o Base\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
            "o Tip\nv 0 0 1\nv 1 0 1\nv 0 1 1\nf 4 5 6\n",
            encoding="utf-8",
        )

        tris_g, offsets_g, groups_g, raw_g = load_3d_mesh_arrays(glb)
        self.assertEqual(raw_g, 2)
        self.assertEqual(len(np.unique(groups_g)), 2)
        self.assertEqual(tris_g.shape, (2, 3, 3))
        self.assertEqual(offsets_g.shape, (2, 3))

        studio = HoloImageStudioWidget()
        try:
            for mesh_path in (glb, obj, stl):
                self.assertTrue(studio.open_image(str(mesh_path)))
                self.assertIsNotNone(studio.canvas._tri_verts)
                studio.canvas.set_transform(explode=0.8, yaw=0.7, pitch=0.35, auto_spin=False)
                pix = studio.grab()
                self.assertFalse(pix.isNull())
                self.assertGreater(pix.width(), 200)
        finally:
            studio.close()


class TestNativeHoloSovereignWidgetC1ToC4(unittest.TestCase):
    def setUp(self):
        self.app = _get_qapp()
        self.tmp = Path(tempfile.mkdtemp(prefix="pai_holo_sov_"))
        self.cog = PerpetualCognitionService(
            episodes_path=self.tmp / "ep.json",
            working_path=self.tmp / "wc.json",
            empathy_path=self.tmp / "emp.json",
            sync_postgres=False,
        )
        self.iot = IoTHubManager(
            devices_path=self.tmp / "iot.json",
            sync_postgres=False,
            sync_cognition=False,
        )
        self.tac = TacticalEngine(
            telemetry_path=self.tmp / "tele.json",
            routines_path=self.tmp / "rout.json",
            sync_postgres=False,
            min_baseline_samples=5,
            min_routine_obs=2,
            cognition_service=self.cog,
            iot_hub=self.iot,
        )
        self.phys = PhysicalEngine(
            actuators_path=self.tmp / "act.json",
            sync_postgres=False,
            sync_cognition=False,
        )
        self.sec = SecurityManager()
        self.sec.mode = "creator"

    def tearDown(self):
        confirm.bind(None, None, None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sovereign_deck_tabs_biometric_isolation_iot_cv_and_estop(self):
        w = HoloSovereignWidget(security_manager=self.sec)
        w.bind_engines(
            cognition_fn=lambda: self.cog,
            iot_fn=lambda: self.iot,
            tactical_fn=lambda: self.tac,
            physical_fn=lambda: self.phys,
        )
        try:
            # C1: Pin goal + semantic recall inside PyQt6 widget
            w.open_tab("cognition")
            w._goal_in.setText("Verify native PyQt6 holographic goals")
            w._on_pin_goal()
            self.assertEqual(w._goal_list.item(0).text(), "Verify native PyQt6 holographic goals")
            self.cog.record_turn("user", "Calibrate holographic C1 search pipeline.", security_mode="creator")
            w._recall_in.setText("holographic pipeline")
            w._on_recall_search()
            self.assertIn("Calibrate holographic", w._recall_out.toPlainText())

            # Normal user mode hides private goals & IoT mutations
            self.sec.mode = "normal"
            w.refresh_active_tab()
            self.assertIn("hidden in normal mode", w._goal_list.item(0).text())
            w.open_tab("iot")
            self.assertIn("restricted to Creator", w._iot_summary_lbl.text())

            # C2: Creator IoT tab executes real local HTTP device control
            http_calls = []

            class _H(BaseHTTPRequestHandler):
                def do_POST(self):
                    n = int(self.headers.get("Content-Length", "0"))
                    http_calls.append(json.loads(self.rfile.read(n).decode("utf-8")))
                    body = json.dumps({"power": "ON"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *args):
                    pass

            srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                self.sec.mode = "creator"
                self.iot.register_device(
                    device_id="holo_lamp",
                    name="Holo Desk Lamp",
                    protocol="http_rest",
                    endpoint=f"http://127.0.0.1:{srv.server_address[1]}",
                )
                w.open_tab("iot")
                w._iot_list.setCurrentRow(0)
                w._on_iot_control("turn_on")
                deadline = time.time() + 2.0
                while not http_calls and time.time() < deadline:
                    self.app.processEvents()
                    time.sleep(0.05)
                self.assertEqual(len(http_calls), 1)
                self.assertEqual(http_calls[0]["command"], "turn_on")
            finally:
                srv.shutdown()
                srv.server_close()

            # C3: Tactical ML status & spike anomaly display inside PyQt6 widget
            for i in range(6):
                self.tac.record_telemetry({"cpu_percent": 18.0 + i, "ram_percent": 40.0, "gpu_percent": 10.0, "vram_used_mb": 900.0, "cpu_temp_c": 50.0}, persist_pg=False)
            self.tac.record_telemetry({"cpu_percent": 95.0, "ram_percent": 94.0, "gpu_percent": 98.0, "vram_used_mb": 7800.0, "cpu_temp_c": 90.0}, persist_pg=False)
            w.open_tab("tactical")
            self.assertIn("ALERT", w._tac_badge.text())
            self.assertIn("ANOMALY", w._tac_badge.text())

            # C4: Annotated OpenCV scene preview + universal E-STOP even when locked
            frame_p = self.tmp / "bench.png"
            img = np.full((180, 240, 3), 240, dtype=np.uint8)
            cv2.rectangle(img, (40, 40), (140, 120), (20, 120, 220), -1)
            cv2.imwrite(str(frame_p), img)
            obs = self.phys.analyze_scene(frame_p, use_vlm=False, output_dir=self.tmp, security_mode="creator")
            w.open_tab("physical")
            w._on_async_done("physical_cv", obs)
            pm = w._phys_preview_lbl.pixmap()
            self.assertIsNotNone(pm)
            self.assertFalse(pm.isNull())

            self.sec.mode = "locked"
            w._trigger_estop()
            self.assertTrue(self.phys.actuators.is_estop_active()[0])
            self.assertIn("LATCHED", w._estop_btn.text())

            # Clear E-Stop blocked for normal, gated behind confirm.py for Creator
            confirm.bind(show=lambda *a: None, hide=lambda: None, log=lambda *a: None)
            self.sec.mode = "normal"
            w._on_clear_estop()
            self.assertTrue(self.phys.actuators.is_estop_active()[0])

            self.sec.mode = "creator"
            w._on_clear_estop()
            self.assertIn("[CONFIRMATION_PENDING]", w._status_bar.text())
            confirm.resolve(True)
            deadline = time.time() + 2.0
            while self.phys.actuators.is_estop_active()[0] and time.time() < deadline:
                self.app.processEvents()
                time.sleep(0.05)
            self.assertFalse(self.phys.actuators.is_estop_active()[0])
        finally:
            w.close()

    def test_mainwindow_and_paiui_holo_deck_and_studio_integration(self):
        import ui

        pui = ui.PaiUI(str(PAI_DIR / "config" / "face.png"))
        win = pui._win
        if getattr(pui, "_splash", None) is not None:
            pui._splash.close()
        try:
            win.show()
            self.app.processEvents()
            self.assertTrue(hasattr(win, "_studio_btn"))
            self.assertTrue(hasattr(win, "_sov_btn"))
            self.assertFalse(win._holo_studio.isVisible())
            self.assertFalse(win._sovereign_widget.isVisible())

            pui.set_security_manager(self.sec)
            win._sovereign_widget.bind_engines(
                cognition_fn=lambda: self.cog,
                iot_fn=lambda: self.iot,
                tactical_fn=lambda: self.tac,
                physical_fn=lambda: self.phys,
            )

            win._studio_btn.click()
            self.app.processEvents()
            self.assertTrue(win._holo_studio.isVisible())

            pui.open_sovereign_deck("tactical")
            self.app.processEvents()
            self.assertTrue(win._sovereign_widget.isVisible())
            self.assertEqual(win._sovereign_widget._stack.currentIndex(), 2)

            pui.refresh_sovereign_deck("physical")
            self.app.processEvents()
            self.assertEqual(win._sovereign_widget._stack.currentIndex(), 3)
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
