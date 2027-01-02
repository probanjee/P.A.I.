"""Non-intrusive room/input presence detector for unattended background automation."""
from __future__ import annotations

import ctypes
import sys
from typing import Any


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def windows_idle_seconds() -> float:
    """Return user input idle duration in seconds via Win32 GetLastInputInfo."""
    if sys.platform != "win32":
        return 0.0
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick = ctypes.windll.kernel32.GetTickCount()
        elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
        return float(elapsed_ms) / 1000.0
    except Exception:
        return 0.0


class PresenceDetector:
    """Estimates whether the Creator is in front of P.A.I. or away from the room."""

    def __init__(self, *, idle_threshold_s: float = 180.0):
        self.idle_threshold_s = max(15.0, float(idle_threshold_s))

    def snapshot(
        self,
        *,
        security_manager=None,
        check_camera: bool = False,
    ) -> dict[str, Any]:
        idle_s = windows_idle_seconds()
        locked = bool(security_manager.is_locked()) if security_manager is not None else False
        face_present: bool | None = None
        if check_camera:
            face_present = self._quick_face_check()

        away = locked or (idle_s >= self.idle_threshold_s) or (face_present is False and idle_s >= 30.0)
        reasons: list[str] = []
        if locked:
            reasons.append("session_locked")
        if idle_s >= self.idle_threshold_s:
            reasons.append(f"idle_{int(idle_s)}s")
        if face_present is False:
            reasons.append("no_face_in_room")
        if not reasons:
            reasons.append("creator_active")

        return {
            "away": bool(away),
            "locked": locked,
            "idle_seconds": round(idle_s, 1),
            "face_present": face_present,
            "reason": ", ".join(reasons),
        }

    def _quick_face_check(self) -> bool | None:
        try:
            import cv2
            from actions.screen_processor import _get_camera_index, _cv2_backend
            cap = cv2.VideoCapture(_get_camera_index(), _cv2_backend())
            if not cap.isOpened():
                return None
            for _ in range(3):
                cap.read()
            ret, frame = cap.read()
            cap.release()
            if not ret or frame is None:
                return None
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            haar_p = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            clf = cv2.CascadeClassifier(haar_p)
            faces = clf.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(40, 40))
            return len(faces) > 0
        except Exception:
            return None
