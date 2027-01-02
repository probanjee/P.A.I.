"""Zero-API-cost iPhone cellular transport via Windows 11 Phone Link + Bluetooth HFP."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

from core.telephony.android_hfp_bridge import CallTransport, sanitize_phone_number
from core.telephony.audio_utils import (
    capture_hfp_utterance,
    load_telephony_config,
    play_tts_to_device,
)

_CNW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def list_iphone_hfp_endpoints(custom_name_hint: str = "") -> dict[str, Any]:
    """Inspect Windows sound devices for paired iPhone Hands-Free Profile (HFP) channels."""
    inputs: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []
    hint = (custom_name_hint or "").strip().lower()
    try:
        import sounddevice as sd
        for idx, dev in enumerate(sd.query_devices()):
            name = str(dev.get("name") or "")
            low = name.lower()
            is_hfp = ("hands-free" in low) or ("hf audio" in low) or ("hfp" in low) or ("bthhfenum" in low)
            matches_iphone = ("iphone" in low) or (hint and hint in low)
            if not (is_hfp and matches_iphone):
                continue
            rec = {"index": idx, "name": name, "sr": int(dev.get("default_samplerate") or 16000)}
            if int(dev.get("max_input_channels") or 0) > 0:
                inputs.append(rec)
            if int(dev.get("max_output_channels") or 0) > 0:
                outputs.append(rec)
    except Exception:
        pass
    return {"inputs": inputs, "outputs": outputs}


def is_phonelink_installed() -> bool:
    if sys.platform != "win32":
        return False
    pkg_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages" / "Microsoft.YourPhone_8wekyb3d8bbwe"
    if pkg_dir.exists():
        return True
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-AppxPackage Microsoft.YourPhone).Name"],
            capture_output=True, text=True, timeout=6, **_CNW,
        )
        return "Microsoft.YourPhone" in (res.stdout or "")
    except Exception:
        return False


def is_phonelink_running() -> bool:
    try:
        import psutil
        for proc in psutil.process_iter(["name"]):
            if str(proc.info.get("name") or "").lower() == "phoneexperiencehost.exe":
                return True
    except Exception:
        pass
    return False


def preflight_iphone_phonelink_check(config_path=None) -> dict[str, Any]:
    """Honest preflight for dialing real carrier numbers through iPhone eSIM via Phone Link HFP."""
    cfg = load_telephony_config(config_path)
    hint = str(cfg.get("iphone_hfp_name") or "").strip()
    installed = is_phonelink_installed()
    running = is_phonelink_running()
    hfp = list_iphone_hfp_endpoints(custom_name_hint=hint)

    missing: list[str] = []
    setup_steps: list[str] = []
    if not installed:
        missing.append("Microsoft Phone Link (Microsoft.YourPhone) not installed")
        setup_steps.append("Install/enable Phone Link from Microsoft Store on Windows 11.")
    if not (hfp["inputs"] and hfp["outputs"]):
        if running:
            missing.append(
                "Phone Link is open, but iPhone Bluetooth Hands-Free (HFP) audio endpoint is not paired/connected on Windows yet"
            )
        else:
            missing.append("iPhone Hands-Free Bluetooth (HFP) audio endpoint not active")
        setup_steps.append(
            "In Windows Phone Link -> iPhone, complete Bluetooth pairing (scan QR code with iPhone Camera, "
            "accept code on both devices, and enable Show Notifications + Calls under iPhone Bluetooth settings for this PC), "
            "or use Free SIP VoIP / WebSocket API without Bluetooth."
        )

    return {
        "ready": bool(installed and hfp["inputs"] and hfp["outputs"]),
        "phonelink_installed": installed,
        "phonelink_running": running,
        "hfp_inputs": hfp["inputs"],
        "hfp_outputs": hfp["outputs"],
        "missing": missing,
        "setup_steps": setup_steps,
    }


def _find_phonelink_windows():
    from pywinauto import Desktop
    desk = Desktop(backend="uia")
    wins = []
    for w in desk.windows():
        try:
            title = (w.window_text() or "").strip()
            low = title.lower()
            if "phone link" in low or "your phone" in low or "calling" in low or "iphone" in low:
                # Filter by PhoneExperienceHost pid if possible
                wins.append(w)
        except Exception:
            continue
    return wins


class IPhonePhoneLinkTransport(CallTransport):
    """Drives Windows 11 Phone Link UIA + iPhone Bluetooth HFP to dial carrier numbers via eSIM."""

    name = "iphone_phonelink_hfp"

    def __init__(self, input_dev: int | None = None, output_dev: int | None = None):
        self._in_dev = input_dev
        self._out_dev = output_dev
        self._active = False
        self._dialed = ""

    def _ensure_phonelink_open(self) -> None:
        if not is_phonelink_running():
            subprocess.Popen(
                ["explorer.exe", "shell:AppsFolder\\Microsoft.YourPhone_8wekyb3d8bbwe!App"],
                **_CNW,
            )
            time.sleep(2.0)

    def dial(self, phone_number: str) -> tuple[bool, str]:
        clean = sanitize_phone_number(phone_number)
        if not clean:
            return False, f"Invalid phone number: {phone_number!r}"

        chk = preflight_iphone_phonelink_check()
        if not chk["ready"]:
            return False, "iPhone Phone Link not ready: " + "; ".join(chk["missing"])

        if self._in_dev is None and chk["hfp_inputs"]:
            self._in_dev = chk["hfp_inputs"][0]["index"]
        if self._out_dev is None and chk["hfp_outputs"]:
            self._out_dev = chk["hfp_outputs"][0]["index"]

        try:
            self._ensure_phonelink_open()
            wins = _find_phonelink_windows()
            if not wins:
                return False, "Phone Link window did not appear — pair and open Phone Link with iPhone first."
            main_w = wins[0]
            try:
                main_w.set_focus()
            except Exception:
                pass

            # Navigate to Calls section if button exists
            for ctrl in main_w.descendants(control_type="TabItem") + main_w.descendants(control_type="Button"):
                nm = (ctrl.window_text() or "").strip().lower()
                if nm == "calls":
                    try:
                        ctrl.click_input()
                        time.sleep(0.4)
                    except Exception:
                        pass
                    break

            # Fill dial / search input in Phone Link Calls tab
            dial_box = None
            for ed in main_w.descendants(control_type="Edit"):
                nm = (ed.window_text() or "").strip().lower()
                if any(k in nm for k in ("phone", "number", "dial", "search", "name")):
                    dial_box = ed
                    break
            if dial_box is None:
                eds = main_w.descendants(control_type="Edit")
                if eds:
                    dial_box = eds[0]
            if dial_box is None:
                return False, "Could not locate Phone Link number/dial input box."

            dial_box.click_input()
            time.sleep(0.15)
            dial_box.type_keys("^a{BACKSPACE}" + clean, with_spaces=False)
            time.sleep(0.25)

            # Click Call button inside Phone Link Calls pane
            clicked_call = False
            for btn in main_w.descendants(control_type="Button"):
                nm = (btn.window_text() or "").strip().lower()
                if nm in ("call", "dial", "place call") or nm.startswith("call "):
                    btn.click_input()
                    clicked_call = True
                    break
            if not clicked_call:
                dial_box.type_keys("{ENTER}")

            self._dialed = clean
            self._active = True
            return True, f"Dialing {clean} through iPhone eSIM via Windows Phone Link HFP"
        except Exception as e:
            return False, f"Phone Link UIA dial error: {e}"

    def wait_for_answer(self, timeout_s: float = 25.0) -> tuple[bool, str]:
        deadline = time.monotonic() + max(3.0, float(timeout_s))
        saw_dialing = False
        while time.monotonic() < deadline and self._active:
            try:
                wins = _find_phonelink_windows()
                texts: list[str] = []
                for w in wins:
                    for el in w.descendants(control_type="Text") + w.descendants(control_type="Button"):
                        t = (el.window_text() or "").strip()
                        if t:
                            texts.append(t)
                joined = " | ".join(texts)
                low = joined.lower()
                if "calling" in low or "ringing" in low or "end call" in low or "hang up" in low:
                    saw_dialing = True
                if re.search(r"\b\d{1,2}:\d{2}\b", joined) and "calling" not in low and "ringing" not in low:
                    return True, "Call connected via iPhone eSIM (Phone Link timer active)."
                if saw_dialing and ("call ended" in low or "disconnected" in low):
                    return False, "Call ended or declined on iPhone."
            except Exception:
                pass
            time.sleep(0.5)
        return False, "Timed out waiting for iPhone Phone Link call answer."

    def speak(self, text: str, language: str = "English") -> None:
        try:
            play_tts_to_device(text, language=language, out_dev=self._out_dev, target_sr=16000)
        except Exception as e:
            print(f"[Telephony:iPhoneHFP] TTS playback error: {e}")

    def listen(self, timeout_s: float = 9.0) -> tuple[bytes, int]:
        return capture_hfp_utterance(
            in_dev=self._in_dev,
            is_active_fn=lambda: self._active,
            timeout_s=timeout_s,
            sr=16000,
            label="iPhoneHFP",
        )

    def hangup(self) -> None:
        self._active = False
        try:
            wins = _find_phonelink_windows()
            for w in wins:
                for btn in w.descendants(control_type="Button"):
                    nm = (btn.window_text() or "").strip().lower()
                    if nm in ("end call", "hang up", "decline", "end"):
                        btn.click_input()
                        return
        except Exception:
            pass
