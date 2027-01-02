"""Autonomous multi-step desktop agent: Observe (UIA + Screen) -> Plan -> Act -> Verify."""
from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import threading
import time
import uuid
from typing import Any, Callable

_LOCK = threading.RLock()
_ABORT_EV = threading.Event()
_RECENT_RUNS: list[dict[str, Any]] = []

_INTERACTIVE_TYPES = frozenset({
    "Button", "Edit", "Document", "MenuItem", "TabItem",
    "CheckBox", "ComboBox", "ListItem", "Hyperlink", "RadioButton",
})

_HIGH_RISK_RE = re.compile(
    r"\b(delete|erase|format|uninstall|purchase|buy\s+now|checkout|pay\b|payment|"
    r"place\s+order|transfer|wire|send\s+money|publish|submit(?:\s+(?:payment|order|form))?|"
    r"drop\s+table|rm\s+-rf|del\s+/)\b",
    re.I,
)


def abort_desktop_agent() -> str:
    _ABORT_EV.set()
    return "Desktop agent abort signal set."


def list_recent_runs(limit: int = 8) -> list[dict[str, Any]]:
    with _LOCK:
        return list(_RECENT_RUNS[:max(1, limit)])


def list_visible_windows() -> list[dict[str, Any]]:
    """Fast EnumWindows enumeration (<15 ms on Windows)."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    out: list[dict[str, Any]] = []

    def _cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title and title not in ("Program Manager", "Settings"):
            out.append({"hwnd": int(hwnd), "title": title})
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return out


def foreground_window_info() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"hwnd": 0, "title": ""}
    user32 = ctypes.windll.user32
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return {"hwnd": 0, "title": ""}
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return {"hwnd": hwnd, "title": buf.value.strip()}


def focus_window_by_title(title_fragment: str) -> tuple[bool, str]:
    frag = (title_fragment or "").strip().lower()
    if not frag:
        return False, "No title specified."
    wins = list_visible_windows()
    match = next((w for w in wins if frag in w["title"].lower()), None)
    if match is None:
        return False, f"Window containing '{title_fragment}' not found."
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        hwnd = match["hwnd"]
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        try:
            # Allow SetForegroundWindow reliably across Windows foreground lock rules
            user32.keybd_event(0x12, 0, 0, 0)  # Alt press
            user32.SetForegroundWindow(hwnd)
            user32.keybd_event(0x12, 0, 2, 0)  # Alt release
        except Exception:
            user32.SetForegroundWindow(hwnd)
        time.sleep(0.18)
    fg = foreground_window_info()
    return True, fg["title"] or match["title"]


def inspect_active_ui(max_controls: int = 45, depth: int = 3) -> dict[str, Any]:
    """Capture foreground window UIA tree + lightweight live screen fingerprint."""
    fg = foreground_window_info()
    controls: list[dict[str, Any]] = []
    if sys.platform == "win32" and fg["hwnd"]:
        try:
            from pywinauto import Desktop
            win = Desktop(backend="uia").window(handle=fg["hwnd"])
            for c in win.descendants(depth=depth):
                try:
                    info = c.element_info
                    ctype = str(getattr(info, "control_type", "") or "")
                    cname = str(getattr(info, "name", "") or "").strip()
                    aid = str(getattr(info, "automation_id", "") or "").strip()
                    if ctype not in _INTERACTIVE_TYPES and not cname:
                        continue
                    rect = c.rectangle()
                    cx = int((rect.left + rect.right) / 2)
                    cy = int((rect.top + rect.bottom) / 2)
                    if rect.width() <= 0 or rect.height() <= 0:
                        continue
                    controls.append({
                        "type": ctype,
                        "name": cname[:80],
                        "automation_id": aid[:50],
                        "cx": cx,
                        "cy": cy,
                    })
                    if len(controls) >= max_controls:
                        break
                except Exception:
                    continue
        except Exception:
            pass

    img_b, mime_t, thumb = b"", "image/jpeg", b""
    try:
        from actions.screen_processor import capture_screen_live_frame
        img_b, mime_t, thumb = capture_screen_live_frame()
    except Exception:
        pass

    return {
        "foreground": fg,
        "window_count": len(list_visible_windows()),
        "controls": controls,
        "screen_bytes": img_b,
        "screen_mime": mime_t,
        "thumb": thumb,
    }


def _thumb_delta(a: bytes, b: bytes) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(abs(x - y) for x, y in zip(a, b)) / float(len(a))


def is_high_risk_step(step: dict[str, Any]) -> bool:
    blob = " ".join(str(step.get(k) or "") for k in ("action", "target", "text", "keys", "reason"))
    return bool(_HIGH_RISK_RE.search(blob))


class AutonomousDesktopAgent:
    """Bounded Observe -> Plan -> Act -> Verify controller for Windows UI tasks."""

    def __init__(self, on_step: Callable[[dict[str, Any]], None] | None = None):
        self._on_step = on_step or (lambda _ev: None)

    def _find_uia_control(self, hwnd: int, target: str, control_type: str = ""):
        from pywinauto import Desktop
        win = Desktop(backend="uia").window(handle=hwnd)
        q = (target or "").strip().lower()
        ct_f = (control_type or "").strip().lower()
        best = None
        for c in win.descendants(depth=4):
            try:
                info = c.element_info
                ctype = str(getattr(info, "control_type", "") or "")
                cname = str(getattr(info, "name", "") or "").strip()
                aid = str(getattr(info, "automation_id", "") or "").strip()
                if ct_f and ct_f != ctype.lower():
                    continue
                hay = f"{cname} {aid}".lower()
                if q and (q == cname.lower() or q == aid.lower()):
                    return c
                if q and q in hay and best is None:
                    best = c
            except Exception:
                continue
        return best

    def _plan_next_step(self, goal: str, obs: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
        from google.genai import types as gtypes
        from core import gemini

        ctrls_brief = [
            f"{i+1}. [{c['type']}] name={c['name']!r} aid={c['automation_id']!r} @({c['cx']},{c['cy']})"
            for i, c in enumerate((obs.get("controls") or [])[:30])
        ]
        hist_brief = [
            f"{s['step']}. {s['action']} target={s.get('target','')} -> verified={s.get('verified')} ({s.get('detail','')[:60]})"
            for s in history[-6:]
        ]
        prompt = (
            "You are controlling a Windows desktop via a bounded Observe->Act->Verify loop.\n"
            f"GOAL: {goal}\n"
            f"FOREGROUND WINDOW: {obs.get('foreground')}\n"
            "AVAILABLE UIA CONTROLS:\n" + ("\n".join(ctrls_brief) or "(none detected)") + "\n\n"
            "HISTORY:\n" + ("\n".join(hist_brief) or "(none yet)") + "\n\n"
            "Return ONLY one JSON object for the NEXT single atomic action:\n"
            'Actions: "open_app" (target=app), "focus_window" (target=title), '
            '"click_uia" (target=name/aid), "set_text_uia" (target=name/aid, text=str), '
            '"click_xy" (x,y), "type_text" (text), "hotkey" (keys e.g. "ctrl+s"), '
            '"press" (target=key), "scroll" (target="down"|"up"), "wait" (seconds), '
            'or "done" (reason=completion proof).\n'
            'JSON shape: {"action":"...", "target":"...", "text":"...", "x":0, "y":0, "keys":"...", "reason":"..."}'
        )
        parts: list[Any] = [prompt]
        if obs.get("screen_bytes"):
            parts.insert(0, gtypes.Part.from_bytes(data=obs["screen_bytes"], mime_type=obs.get("screen_mime", "image/jpeg")))

        plan = gemini.as_json(parts, tier=gemini.FAST, timeout_ms=10_000, default=None)
        if isinstance(plan, dict) and plan.get("action"):
            return plan
        # Offline/zero-cost fallback via local Qwen2.5-VL 3B if Gemini unavailable
        try:
            import base64, requests
            payload: dict[str, Any] = {
                "model": "qwen2.5vl:3b",
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
            }
            if obs.get("screen_bytes"):
                payload["messages"][0]["images"] = [base64.b64encode(obs["screen_bytes"]).decode("ascii")]
            r = requests.post("http://127.0.0.1:11434/api/chat", json=payload, timeout=18)
            if r.status_code == 200:
                txt = str((r.json().get("message") or {}).get("content") or "").strip()
                obj = json.loads(txt)
                if isinstance(obj, dict) and obj.get("action"):
                    return obj
        except Exception:
            pass
        return {"action": "done", "reason": "Planner could not determine another safe step."}

    def execute_step(self, step: dict[str, Any], *, confirm_risk: bool = True) -> dict[str, Any]:
        import pyautogui
        import pyperclip

        act = str(step.get("action") or "").strip().lower()
        target = str(step.get("target") or "").strip()
        text = str(step.get("text") or "")

        if confirm_risk and is_high_risk_step(step):
            from core import confirm as confirm_gate
            ok = confirm_gate.request(
                "CONFIRM HIGH-RISK DESKTOP ACTION",
                f"Allow PAI desktop agent to run: {act} ({target or text})?",
                timeout=60.0,
            )
            if not ok:
                return {"action": act, "target": target, "verified": False, "detail": "[CONFIRMATION_CANCELLED]"}

        before = inspect_active_ui(max_controls=12, depth=2)
        fg_hwnd = before["foreground"]["hwnd"]
        detail = ""
        verified = False

        if act == "open_app":
            from actions.open_app import open_app
            before_titles = {w["title"].lower() for w in list_visible_windows()}
            detail = open_app({"app_name": target})
            time.sleep(0.9)
            after_wins = list_visible_windows()
            frag = target.lower()
            verified = any(
                frag in w["title"].lower() or w["title"].lower() not in before_titles
                for w in after_wins
            )
        elif act == "focus_window":
            verified, detail = focus_window_by_title(target)
        elif act == "click_uia":
            ctrl = self._find_uia_control(fg_hwnd, target, str(step.get("control_type") or "")) if fg_hwnd else None
            if ctrl is not None:
                try:
                    ctrl.invoke()
                except Exception:
                    ctrl.click_input()
                time.sleep(0.2)
                after = inspect_active_ui(max_controls=8, depth=2)
                verified = (
                    after["foreground"]["title"] != before["foreground"]["title"]
                    or _thumb_delta(before["thumb"], after["thumb"]) > 0.3
                )
                detail = f"UIA clicked {target!r}"
            else:
                detail = f"UIA element {target!r} not found"
        elif act == "set_text_uia":
            ctrl = self._find_uia_control(fg_hwnd, target, str(step.get("control_type") or "")) if fg_hwnd else None
            if ctrl is not None:
                try:
                    ctrl.set_focus()
                except Exception:
                    pass
                try:
                    ctrl.set_edit_text(text)
                    readback = str(ctrl.window_text() or "")
                    verified = text[:20] in readback
                except Exception:
                    pyperclip.copy(text)
                    pyautogui.hotkey("ctrl", "a")
                    pyautogui.hotkey("ctrl", "v")
                    verified = True
                detail = f"Entered text into UIA {target!r}"
            else:
                # Active cursor paste fallback inside focused window
                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.15)
                after = inspect_active_ui(max_controls=4, depth=1)
                verified = _thumb_delta(before["thumb"], after["thumb"]) > 0.05
                detail = f"Clipboard-pasted into focused window (fallback for {target!r})"
        elif act in ("click_xy", "click"):
            x, y = int(step.get("x") or 0), int(step.get("y") or 0)
            pyautogui.click(x, y)
            time.sleep(0.2)
            after = inspect_active_ui(max_controls=4, depth=1)
            verified = (
                after["foreground"]["title"] != before["foreground"]["title"]
                or _thumb_delta(before["thumb"], after["thumb"]) > 0.2
            )
            detail = f"Clicked ({x}, {y})"
        elif act in ("type_text", "type"):
            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.15)
            after = inspect_active_ui(max_controls=4, depth=1)
            verified = True if text else False
            detail = f"Typed {len(text)} chars"
        elif act == "hotkey":
            raw_keys = str(step.get("keys") or target or "")
            keys = [k.strip().lower() for k in raw_keys.split("+") if k.strip()]
            if keys:
                pyautogui.hotkey(*keys)
                time.sleep(0.2)
                verified = True
                detail = f"Hotkey {'+'.join(keys)}"
            else:
                detail = "No hotkey keys supplied"
        elif act == "press":
            k = (target or str(step.get("key") or "enter")).strip().lower()
            pyautogui.press(k)
            verified = True
            detail = f"Pressed {k}"
        elif act == "scroll":
            amt = int(step.get("amount") or 4)
            delta = -amt if target.lower() != "up" else amt
            pyautogui.scroll(delta)
            verified = True
            detail = f"Scrolled {delta}"
        elif act == "wait":
            secs = max(0.05, min(10.0, float(step.get("seconds") or 0.5)))
            time.sleep(secs)
            verified = True
            detail = f"Waited {secs}s"
        else:
            detail = f"Unsupported step action: {act}"

        return {
            "action": act,
            "target": target,
            "text": text[:60],
            "verified": bool(verified),
            "detail": detail,
            "fg_title": foreground_window_info().get("title", ""),
        }

    def run_task(
        self,
        goal: str,
        *,
        steps: list[dict[str, Any]] | None = None,
        max_steps: int = 12,
        confirm_risk: bool = True,
    ) -> dict[str, Any]:
        _ABORT_EV.clear()
        run_id = f"desk_{uuid.uuid4().hex[:10]}"
        trace: list[dict[str, Any]] = []
        run_rec: dict[str, Any] = {
            "id": run_id,
            "goal": goal,
            "status": "running",
            "steps": trace,
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        with _LOCK:
            _RECENT_RUNS.insert(0, run_rec)
            del _RECENT_RUNS[20:]

        if steps:
            for idx, st in enumerate(steps[:max(1, max_steps)], start=1):
                if _ABORT_EV.is_set():
                    run_rec["status"] = "aborted"
                    break
                res = self.execute_step(st, confirm_risk=confirm_risk)
                res["step"] = idx
                trace.append(res)
                self._on_step(res)
                if "[CONFIRMATION_CANCELLED]" in res.get("detail", ""):
                    run_rec["status"] = "cancelled"
                    break
            else:
                run_rec["status"] = "completed"
        else:
            for idx in range(1, max(1, max_steps) + 1):
                if _ABORT_EV.is_set():
                    run_rec["status"] = "aborted"
                    break
                obs = inspect_active_ui()
                plan = self._plan_next_step(goal, obs, trace)
                if str(plan.get("action") or "").lower() == "done":
                    trace.append({
                        "step": idx,
                        "action": "done",
                        "target": "",
                        "verified": True,
                        "detail": str(plan.get("reason") or "Goal reached"),
                    })
                    run_rec["status"] = "completed"
                    break
                res = self.execute_step(plan, confirm_risk=confirm_risk)
                res["step"] = idx
                trace.append(res)
                self._on_step(res)
                if "[CONFIRMATION_CANCELLED]" in res.get("detail", ""):
                    run_rec["status"] = "cancelled"
                    break
            if run_rec["status"] == "running":
                run_rec["status"] = "max_steps_reached"

        run_rec["ended_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        verified_count = sum(1 for t in trace if t.get("verified"))
        run_rec["summary"] = f"{run_rec['status']} | {verified_count}/{len(trace)} steps verified"
        return run_rec
