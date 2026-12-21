"""Launch the locally installed God’s Eye View globe from PAI."""
from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_VIEWER = _ROOT / "vendor" / "gods-eye-view"
_VITE = _VIEWER / "node_modules" / "vite" / "bin" / "vite.js"
_LOG = _ROOT / "logs" / "gods_eye_view.log"
_lock = threading.RLock()
_server: subprocess.Popen | None = None
_url = ""

PLUGIN = {
    "name": "gods_eye_view",
    "description": (
        "Open the local God’s Eye View 3D globe in the browser, check whether "
        "PAI’s viewer is running, or stop it. Use when the user asks to open "
        "God’s Eye View or the globe viewer."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["open", "status", "stop"],
                "description": "Open the viewer, report its status, or stop PAI’s viewer.",
            }
        },
        "required": ["action"],
    },
}


def _running() -> bool:
    return _server is not None and _server.poll() is None


def _stop() -> None:
    global _server, _url
    with _lock:
        if _running():
            _server.terminate()
            try:
                _server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _server.kill()
                _server.wait(timeout=5)
        _server, _url = None, ""


atexit.register(_stop)


def _free_port() -> int:
    for port in range(4173, 4193):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No available local port between 4173 and 4192.")


def _start() -> str:
    global _server, _url
    if _running():
        return _url
    node = shutil.which("node")
    if not node or not _VITE.is_file():
        raise RuntimeError("Install Node.js 24.14 or newer in the 24.x series and run npm ci in vendor/gods-eye-view.")

    port = _free_port()
    _url = f"http://127.0.0.1:{port}"
    _LOG.parent.mkdir(parents=True, exist_ok=True)
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with _LOG.open("a", encoding="utf-8") as log:
        _server = subprocess.Popen(
            [node, str(_VITE), "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
            cwd=_VIEWER, stdout=log, stderr=subprocess.STDOUT, **options,
        )
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline and _running():
        try:
            with urllib.request.urlopen(_url, timeout=1) as response:
                if response.status == 200 and _running():
                    return _url
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.3)
    _stop()
    raise RuntimeError(f"The viewer did not start. See {_LOG}.")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action", "open")).lower().strip()
    try:
        with _lock:
            if action == "status":
                return f"God’s Eye View is running at {_url}." if _running() else "God’s Eye View is stopped."
            if action == "stop":
                _stop()
                return "God’s Eye View is stopped."
            if action != "open":
                return "Choose open, status, or stop for God’s Eye View."
            url = _start()
        opened = webbrowser.open(url)
        return f"God’s Eye View is running at {url}." + ("" if opened else " Open that address in your browser.")
    except Exception as exc:
        return f"God’s Eye View could not complete that request: {exc}"
