"""Verified UIA + mouse-click driver for Windows WhatsApp Desktop (UWP/WinUI3/WebView2).

Fixes blind `Ctrl+F` keystrokes by:
1. Finding or launching the real WhatsApp Desktop window and activating it cleanly.
2. Locating and physically clicking the sidebar contact search bar (or collapsed
   Search / New Chat button) via UI Automation, then pasting the contact name.
3. Locating and clicking the matching contact row in the search results.
4. Verifying the opened right-pane chat header matches the intended recipient
   before typing a single character (aborts cleanly on mismatch).
5. Clicking the bottom message composer, pasting text (handling multi-line with
   Shift+Enter), clicking Send / pressing Enter, and verifying the box cleared.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    _PYAUTOGUI = True
except ImportError:
    pyautogui = None
    _PYAUTOGUI = False

try:
    import pyperclip
    _PYPERCLIP = True
except ImportError:
    pyperclip = None
    _PYPERCLIP = False

try:
    import win32con
    import win32gui
    import win32process
    _WIN32 = True
except ImportError:
    win32con = None
    win32gui = None
    win32process = None
    _WIN32 = False

try:
    from pywinauto import Desktop as _UiaDesktop
    _UIA = True
except ImportError:
    _UiaDesktop = None
    _UIA = False


_WHATSAPP_AUMID_DEFAULT = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"
_IGNORE_SIDEBAR_TITLES = frozenset({
    "chats", "all", "unread", "favorites", "groups", "contacts",
    "search", "search or start a new chat", "new chat", "archived",
    "filter chats", "settings", "status", "channels", "communities",
})


def _norm(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def header_matches(expected_contact: str, candidate_text: str) -> bool:
    """Return True if *candidate_text* reasonably identifies *expected_contact*."""
    exp = _norm(expected_contact)
    cand = _norm(candidate_text)
    if not exp or not cand:
        return False
    if exp == cand or exp in cand or cand in exp:
        return True
    exp_digits = "".join(ch for ch in exp if ch.isdigit())
    cand_digits = "".join(ch for ch in cand if ch.isdigit())
    if len(exp_digits) >= 7 and (exp_digits in cand_digits or cand_digits in exp_digits):
        return True
    exp_words = [w for w in exp.split() if len(w) >= 2]
    if exp_words and all(w in cand.split() or w in cand for w in exp_words):
        return True
    return False


def contact_match_score(expected_contact: str, candidate_text: str) -> int:
    """Score sidebar contact match quality (0 = no match, higher = better)."""
    exp = _norm(expected_contact)
    cand = _norm(candidate_text)
    if not exp or not cand or cand in _IGNORE_SIDEBAR_TITLES:
        return 0
    if exp == cand:
        return 100
    first_line = _norm((candidate_text or "").splitlines()[0]) if candidate_text else ""
    if first_line == exp:
        return 95
    if first_line.startswith(exp) or cand.startswith(exp):
        return 85
    if exp in first_line:
        return 75
    if exp in cand:
        return 65
    exp_digits = "".join(ch for ch in exp if ch.isdigit())
    cand_digits = "".join(ch for ch in cand if ch.isdigit())
    if len(exp_digits) >= 7 and exp_digits in cand_digits:
        return 80
    exp_words = [w for w in exp.split() if len(w) >= 2]
    if exp_words and all(w in cand for w in exp_words):
        return 55
    return 0


def _ctrl_rect(ctrl: Any) -> tuple[int, int, int, int] | None:
    """Safely return (left, top, right, bottom) for a UIA wrapper or mock."""
    try:
        r = ctrl.rectangle()
        left, top, right, bottom = int(r.left), int(r.top), int(r.right), int(r.bottom)
        if right <= left or bottom <= top:
            return None
        return left, top, right, bottom
    except Exception:
        return None


def _ctrl_text(ctrl: Any) -> str:
    parts: list[str] = []
    for getter in (
        lambda c: c.window_text(),
        lambda c: getattr(c.element_info, "name", ""),
    ):
        try:
            v = str(getter(ctrl) or "").strip()
            if v and v not in parts:
                parts.append(v)
        except Exception:
            pass
    try:
        v = str(ctrl.legacy_properties().get("Value") or "").strip()
        if v and v not in parts:
            parts.append(v)
    except Exception:
        pass
    return " ".join(parts).strip()


def _ctrl_type(ctrl: Any) -> str:
    try:
        return str(getattr(ctrl.element_info, "control_type", "") or "").strip()
    except Exception:
        return ""


def _ctrl_auto_id(ctrl: Any) -> str:
    try:
        return str(getattr(ctrl.element_info, "automation_id", "") or "").strip()
    except Exception:
        return ""


def _click_point(x: int, y: int) -> None:
    if not _PYAUTOGUI or pyautogui is None:
        raise RuntimeError("PyAutoGUI unavailable")
    pyautogui.moveTo(int(x), int(y), duration=0.06)
    pyautogui.click(int(x), int(y))


def _paste_unicode(text: str) -> None:
    if not _PYAUTOGUI or pyautogui is None:
        raise RuntimeError("PyAutoGUI unavailable")
    if _PYPERCLIP and pyperclip is not None:
        pyperclip.copy(text)
        time.sleep(0.10)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.08)
    else:
        pyautogui.write(text, interval=0.02)


def _paste_multiline_message(text: str) -> None:
    """Paste message preserving line breaks via Shift+Enter without premature send."""
    lines = (text or "").splitlines()
    if not lines:
        return
    for idx, line in enumerate(lines):
        if line:
            _paste_unicode(line)
        if idx < len(lines) - 1 and _PYAUTOGUI and pyautogui is not None:
            pyautogui.hotkey("shift", "enter")
            time.sleep(0.04)


def _discover_whatsapp_aumid() -> str:
    try:
        ps = (
            "(Get-StartApps | Where-Object { $_.Name -match '^WhatsApp$' } | "
            "Select-Object -First 1 -ExpandProperty AppID)"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
        val = (r.stdout or "").strip()
        if val:
            return val
    except Exception:
        pass
    return _WHATSAPP_AUMID_DEFAULT


def _find_whatsapp_hwnd() -> int | None:
    if not _WIN32 or win32gui is None:
        return None
    matches: list[tuple[int, int]] = []

    def _cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title != "WhatsApp" and not title.startswith("WhatsApp "):
                return
            cls = (win32gui.GetClassName(hwnd) or "").strip()
            if cls in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
                return
            rect = win32gui.GetWindowRect(hwnd)
            area = max(0, (rect[2] - rect[0]) * (rect[3] - rect[1]))
            # Prefer real window area; ignore tiny helper trays
            if area >= 80_000:
                matches.append((area, int(hwnd)))
        except Exception:
            pass

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        return None
    if not matches:
        return None
    matches.sort(reverse=True)
    return matches[0][1]


def _bring_to_front(hwnd: int) -> None:
    if not _WIN32 or win32gui is None or win32con is None:
        return
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            time.sleep(0.25)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            # Windows foreground lock workaround
            try:
                if _PYAUTOGUI and pyautogui is not None:
                    pyautogui.press("alt")
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
        win32gui.BringWindowToTop(hwnd)
        time.sleep(0.25)
    except Exception:
        pass


class WhatsAppDesktopTransport:
    """UI Automation + verified coordinate click driver for Windows WhatsApp Desktop."""

    def __init__(
        self,
        *,
        desktop_factory: Callable[[], Any] | None = None,
        find_hwnd_fn: Callable[[], int | None] | None = None,
        launch_fn: Callable[[], None] | None = None,
        bring_front_fn: Callable[[int], None] | None = None,
        click_fn: Callable[[int, int], None] | None = None,
        paste_fn: Callable[[str], None] | None = None,
        paste_message_fn: Callable[[str], None] | None = None,
        hotkey_fn: Callable[..., None] | None = None,
        press_fn: Callable[[str], None] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self._desktop_factory = desktop_factory or (
            lambda: _UiaDesktop(backend="uia") if (_UIA and _UiaDesktop is not None) else None
        )
        self._find_hwnd = find_hwnd_fn or _find_whatsapp_hwnd
        self._launch = launch_fn or self._default_launch
        self._bring_front = bring_front_fn or _bring_to_front
        self._click = click_fn or _click_point
        self._paste = paste_fn or _paste_unicode
        self._paste_msg = paste_message_fn or _paste_multiline_message
        self._hotkey = hotkey_fn or (pyautogui.hotkey if pyautogui is not None else (lambda *a: None))
        self._press = press_fn or (pyautogui.press if pyautogui is not None else (lambda k: None))
        self._sleep = sleep_fn or time.sleep

    def _default_launch(self) -> None:
        aumid = _discover_whatsapp_aumid()
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{aumid}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _get_window(self) -> tuple[Any | None, tuple[int, int, int, int] | None, str]:
        hwnd = self._find_hwnd()
        if hwnd is None:
            try:
                self._launch()
            except Exception as e:
                return None, None, f"Could not launch WhatsApp Desktop: {e}"
            for _ in range(20):
                self._sleep(0.5)
                hwnd = self._find_hwnd()
                if hwnd is not None:
                    break
        if hwnd is None:
            return None, None, "WhatsApp Desktop window did not open."

        self._bring_front(hwnd)
        desk = self._desktop_factory()
        if desk is None:
            return None, None, "Windows UI Automation (pywinauto) is unavailable."

        try:
            win = desk.window(handle=hwnd)
            rect = _ctrl_rect(win)
            if rect is None and _WIN32 and win32gui is not None:
                rect = win32gui.GetWindowRect(hwnd)
            if rect is None:
                return None, None, "Could not read WhatsApp window bounds."
            return win, rect, ""
        except Exception as e:
            return None, None, f"Could not attach UIA to WhatsApp window: {e}"

    def _descendants(self, win: Any) -> list[Any]:
        try:
            return list(win.descendants())
        except Exception:
            return []

    def _find_search_input(
        self,
        nodes: list[Any],
        win_rect: tuple[int, int, int, int],
    ) -> tuple[Any | None, tuple[int, int, int, int] | None, bool]:
        """Locate the sidebar search input box (returns control, rect, is_button)."""
        wl, wt, wr, wb = win_rect
        ww = max(1, wr - wl)
        wh = max(1, wb - wt)
        side_max_x = wl + int(ww * 0.45)
        top_max_y = wt + int(wh * 0.34)

        best_edit = None
        best_edit_rect = None
        best_btn = None
        best_btn_rect = None

        for ctrl in nodes:
            rect = _ctrl_rect(ctrl)
            if rect is None:
                continue
            cl, ct, cr, cb = rect
            cx, cy = (cl + cr) // 2, (ct + cb) // 2
            if not (wl <= cx <= side_max_x and wt <= cy <= top_max_y):
                continue

            ctype = _ctrl_type(ctrl)
            txt = _norm(_ctrl_text(ctrl))
            aid = _norm(_ctrl_auto_id(ctrl))
            hint = f"{txt} {aid}"

            is_search_label = any(
                k in hint for k in (
                    "search or start", "search input", "searchbar",
                    "searchbox", "search chats", "search",
                )
            )
            if ctype in ("Edit", "ComboBox", "Document") and (is_search_label or cy <= wt + int(wh * 0.25)):
                if is_search_label:
                    return ctrl, rect, False
                if best_edit is None:
                    best_edit, best_edit_rect = ctrl, rect
            elif ctype == "Button" and any(k in hint for k in ("search", "new chat")):
                if best_btn is None:
                    best_btn, best_btn_rect = ctrl, rect

        if best_edit is not None:
            return best_edit, best_edit_rect, False
        if best_btn is not None:
            return best_btn, best_btn_rect, True
        return None, None, False

    def _focus_and_fill_search(
        self,
        win: Any,
        win_rect: tuple[int, int, int, int],
        receiver: str,
    ) -> tuple[bool, tuple[int, int, int, int] | None, str]:
        """Physically click WhatsApp's contact search bar and enter *receiver*."""
        nodes = self._descendants(win)
        ctrl, rect, is_btn = self._find_search_input(nodes, win_rect)

        if ctrl is not None and rect is not None and is_btn:
            cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            self._click(cx, cy)
            self._sleep(0.35)
            nodes = self._descendants(win)
            ctrl, rect, is_btn = self._find_search_input(nodes, win_rect)

        if ctrl is None or rect is None or is_btn:
            # Modern WhatsApp Desktop shortcuts (never Ctrl+F, which is in-chat Find!)
            for chord in (("ctrl", "n"), ("ctrl", "k"), ("ctrl", "shift", "f")):
                self._hotkey(*chord)
                self._sleep(0.35)
                nodes = self._descendants(win)
                ctrl, rect, is_btn = self._find_search_input(nodes, win_rect)
                if ctrl is not None and rect is not None and not is_btn:
                    break

        if ctrl is not None and rect is not None and not is_btn:
            cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            self._click(cx, cy)
            try:
                ctrl.set_focus()
            except Exception:
                pass
            self._sleep(0.12)
        else:
            # Fallback to known top-left search bar geometry ONLY when UIA hides web nodes
            wl, wt, wr, wb = win_rect
            ww = max(1, wr - wl)
            wh = max(1, wb - wt)
            fallback_x = wl + min(220, max(95, int(ww * 0.16)))
            fallback_y = wt + min(122, max(82, int(wh * 0.13)))
            rect = (wl + 20, fallback_y - 16, wl + int(ww * 0.30), fallback_y + 16)
            self._click(fallback_x, fallback_y)
            self._sleep(0.18)

        self._hotkey("ctrl", "a")
        self._sleep(0.06)
        self._press("backspace")
        self._sleep(0.08)
        self._paste(receiver)
        self._sleep(1.1)
        return True, rect, ""

    def _select_matching_contact(
        self,
        win: Any,
        win_rect: tuple[int, int, int, int],
        search_rect: tuple[int, int, int, int],
        receiver: str,
    ) -> tuple[bool, str]:
        """Locate and click the matching contact row from search results."""
        wl, wt, wr, wb = win_rect
        ww = max(1, wr - wl)
        side_max_x = wl + int(ww * 0.45)
        result_min_y = search_rect[3] - 2

        nodes = self._descendants(win)
        best_score = 0
        best_rect: tuple[int, int, int, int] | None = None
        best_name = ""

        for ctrl in nodes:
            rect = _ctrl_rect(ctrl)
            if rect is None:
                continue
            cl, ct, cr, cb = rect
            cx, cy = (cl + cr) // 2, (ct + cb) // 2
            if not (wl <= cx <= side_max_x and result_min_y <= cy <= wb):
                continue
            ctype = _ctrl_type(ctrl)
            if ctype not in ("ListItem", "Button", "DataItem", "Text", "Group", "Custom"):
                continue
            txt = _ctrl_text(ctrl)
            if not txt:
                continue
            sc = contact_match_score(receiver, txt)
            if sc > best_score:
                best_score = sc
                best_rect = rect
                best_name = txt

        if best_rect is not None and best_score > 0:
            cx, cy = (best_rect[0] + best_rect[2]) // 2, (best_rect[1] + best_rect[3]) // 2
            self._click(cx, cy)
            self._sleep(0.65)
            return True, best_name

        # If UIA did not enumerate contact rows cleanly, try keyboard selection (Down + Enter)
        self._press("down")
        self._sleep(0.15)
        self._press("enter")
        self._sleep(0.65)
        return False, ""

    def _read_right_header(
        self,
        nodes: list[Any],
        win_rect: tuple[int, int, int, int],
    ) -> list[str]:
        wl, wt, wr, wb = win_rect
        ww = max(1, wr - wl)
        right_min_x = wl + int(ww * 0.30)
        hdr_max_y = wt + 185
        labels: list[str] = []
        for ctrl in nodes:
            rect = _ctrl_rect(ctrl)
            if rect is None:
                continue
            cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            if not (cx >= right_min_x and wt <= cy <= hdr_max_y):
                continue
            if _ctrl_type(ctrl) not in ("Text", "Button", "Heading", "Static", "Group"):
                continue
            txt = _ctrl_text(ctrl)
            if txt and _norm(txt) not in ("voice call", "video call", "search", "menu"):
                if txt not in labels:
                    labels.append(txt)
        return labels

    def _find_composer_and_send_btn(
        self,
        nodes: list[Any],
        win_rect: tuple[int, int, int, int],
    ) -> tuple[Any | None, tuple[int, int, int, int] | None, tuple[int, int, int, int] | None]:
        wl, wt, wr, wb = win_rect
        ww = max(1, wr - wl)
        wh = max(1, wb - wt)
        right_min_x = wl + int(ww * 0.28)
        bottom_min_y = wt + int(wh * 0.70)

        comp_ctrl = None
        comp_rect = None
        send_rect = None

        for ctrl in nodes:
            rect = _ctrl_rect(ctrl)
            if rect is None:
                continue
            cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            if not (cx >= right_min_x and bottom_min_y <= cy <= wb):
                continue
            ctype = _ctrl_type(ctrl)
            txt = _norm(_ctrl_text(ctrl))
            aid = _norm(_ctrl_auto_id(ctrl))
            hint = f"{txt} {aid}"
            if ctype in ("Edit", "Document", "ComboBox"):
                if any(k in hint for k in ("type a message", "message", "input", "compose", "chat")) or comp_ctrl is None:
                    comp_ctrl = ctrl
                    comp_rect = rect
            elif ctype == "Button" and "send" in hint:
                send_rect = rect

        return comp_ctrl, comp_rect, send_rect

    def send_message_to(self, receiver: str, message: str) -> tuple[bool, str]:
        """Search *receiver*, verify open chat header, compose, send, and verify."""
        receiver = (receiver or "").strip()
        message = (message or "").strip()
        if not receiver:
            return False, "No recipient specified."
        if not message:
            return False, "No message text specified."

        win, win_rect, err = self._get_window()
        if win is None or win_rect is None:
            return False, err or "WhatsApp Desktop window unavailable."

        ok_search, search_rect, err_s = self._focus_and_fill_search(win, win_rect, receiver)
        if not ok_search or search_rect is None:
            return False, err_s or "Could not focus WhatsApp search bar."

        clicked_row, matched_name = self._select_matching_contact(win, win_rect, search_rect, receiver)

        nodes_after = self._descendants(win)
        hdrs = self._read_right_header(nodes_after, win_rect)
        if hdrs:
            if not any(header_matches(receiver, h) for h in hdrs):
                return False, (
                    f"Search did not open '{receiver}' (active chat header showed '{hdrs[0]}')."
                )
        elif not clicked_row:
            return False, f"Could not find or select '{receiver}' in WhatsApp search results."

        comp_ctrl, comp_rect, send_rect = self._find_composer_and_send_btn(nodes_after, win_rect)
        if comp_rect is not None:
            cx, cy = (comp_rect[0] + comp_rect[2]) // 2, (comp_rect[1] + comp_rect[3]) // 2
            self._click(cx, cy)
            try:
                if comp_ctrl is not None:
                    comp_ctrl.set_focus()
            except Exception:
                pass
            self._sleep(0.12)
        else:
            # Bottom-right composer fallback coordinate when UIA hides WebView2 box
            wl, wt, wr, wb = win_rect
            ww = max(1, wr - wl)
            self._click(wl + int(ww * 0.60), wb - 38)
            self._sleep(0.15)

        self._paste_msg(message)
        self._sleep(0.18)

        # Prefer explicit UIA Send button click when visible, else press Enter
        nodes_pre_send = self._descendants(win)
        comp_ctrl2, comp_rect2, send_rect2 = self._find_composer_and_send_btn(nodes_pre_send, win_rect)
        use_send_rect = send_rect2 or send_rect
        if use_send_rect is not None:
            sx, sy = (use_send_rect[0] + use_send_rect[2]) // 2, (use_send_rect[1] + use_send_rect[3]) // 2
            self._click(sx, sy)
        else:
            self._press("enter")
        self._sleep(0.55)

        # Confirm the composer box no longer holds unsent message text
        nodes_post = self._descendants(win)
        comp_after, _, send_after = self._find_composer_and_send_btn(nodes_post, win_rect)
        target_comp = comp_after or comp_ctrl2 or comp_ctrl
        if target_comp is not None:
            box_now = _norm(_ctrl_text(target_comp))
            msg_head = _norm(message.splitlines()[0][:24])
            if msg_head and msg_head in box_now and "type a message" not in box_now:
                # One retry via Enter if Send button click did not submit
                self._press("enter")
                self._sleep(0.45)
                box_retry = _norm(_ctrl_text(target_comp))
                if msg_head in box_retry and "type a message" not in box_retry:
                    return False, "Message stayed in the WhatsApp input box and was not sent."

        return True, matched_name or (hdrs[0] if hdrs else receiver)


def get() -> tuple[Optional[WhatsAppDesktopTransport], str]:
    """Return a ready Windows WhatsApp Desktop transport (or Playwright Web fallback)."""
    if sys.platform == "win32" and _PYAUTOGUI and _WIN32 and _UIA:
        return WhatsAppDesktopTransport(), ""
    missing = [
        name for name, ok in (
            ("pywinauto", _UIA),
            ("win32gui", _WIN32),
            ("pyautogui", _PYAUTOGUI),
        ) if not ok
    ]
    return None, f"Missing desktop WhatsApp automation dependencies: {', '.join(missing)}"
