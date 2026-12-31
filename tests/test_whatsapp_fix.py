"""Tests verifying WhatsApp search-bar click, recipient selection, and reply sending."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from actions import send_message as sm
from core import auto_reply as ar
from core import whatsapp_channel as wc
from plugins import _whatsapp_core as wac


class _Rect:
    def __init__(self, left: int, top: int, right: int, bottom: int):
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom


class _ElemInfo:
    def __init__(self, control_type: str, name: str = "", automation_id: str = ""):
        self.control_type = control_type
        self.name = name
        self.automation_id = automation_id


class _FakeCtrl:
    def __init__(
        self,
        control_type: str,
        name: str,
        rect: tuple[int, int, int, int],
        *,
        automation_id: str = "",
        value: str = "",
        on_focus=None,
    ):
        self.element_info = _ElemInfo(control_type, name, automation_id)
        self._rect = _Rect(*rect)
        self._name = name
        self._value = value
        self._on_focus = on_focus

    def rectangle(self):
        return self._rect

    def window_text(self):
        return self._name

    def legacy_properties(self):
        return {"Value": self._value}

    def set_focus(self):
        if self._on_focus:
            self._on_focus(self)


class TestWhatsAppDesktopCoreDriver(unittest.TestCase):
    def test_clicks_search_bar_selects_contact_verifies_header_and_sends_multiline(self):
        events: list[tuple] = []
        state = {"search_expanded": False, "query": "", "chat": "Wrong Person", "composer": "", "sent_msgs": []}

        btn_search = _FakeCtrl("Button", "Search", (36, 86, 76, 120), automation_id="SearchButton")
        edit_search = _FakeCtrl("Edit", "Search or start a new chat", (80, 86, 330, 122), automation_id="SearchBox")
        row_alice = _FakeCtrl("ListItem", "Alice Sen\nYesterday", (24, 150, 340, 210))
        row_bob = _FakeCtrl("ListItem", "Rahul Roy\nHey!", (24, 215, 340, 275))
        comp_box = _FakeCtrl("Edit", "Type a message", (420, 650, 860, 692), automation_id="Composer")
        send_btn = _FakeCtrl("Button", "Send", (870, 650, 916, 692), automation_id="SendButton")

        def _nodes():
            hdr_ctrl = _FakeCtrl("Text", state["chat"], (430, 62, 650, 94))
            out = [hdr_ctrl, comp_box, send_btn]
            if not state["search_expanded"]:
                out.append(btn_search)
            else:
                edit_search._value = state["query"]
                out.append(edit_search)
                if "rahul" in state["query"].lower():
                    out.append(row_bob)
                if "alice" in state["query"].lower():
                    out.append(row_alice)
            comp_box._value = state["composer"] or "Type a message"
            return out

        class _FakeWin:
            def rectangle(self):
                return _Rect(0, 0, 1000, 720)

            def descendants(self):
                return _nodes()

        class _FakeDesktop:
            def window(self, handle=None):
                return _FakeWin()

        active_target = {"target": ""}

        def _click(x: int, y: int):
            events.append(("click", x, y))
            if 36 <= x <= 76 and 86 <= y <= 120:
                state["search_expanded"] = True
                active_target["target"] = "search_btn"
            elif 80 <= x <= 330 and 86 <= y <= 122:
                active_target["target"] = "search_edit"
            elif 24 <= x <= 340 and 215 <= y <= 275 and state["search_expanded"]:
                state["chat"] = "Rahul Roy"
                active_target["target"] = "contact_row"
            elif 420 <= x <= 860 and 650 <= y <= 692:
                active_target["target"] = "composer"
            elif 870 <= x <= 916 and 650 <= y <= 692:
                if state["composer"]:
                    state["sent_msgs"].append((state["chat"], state["composer"]))
                    state["composer"] = ""

        def _paste(txt: str):
            events.append(("paste", active_target["target"], txt))
            if active_target["target"] == "search_edit":
                state["query"] += txt
            elif active_target["target"] == "composer":
                state["composer"] += txt

        def _paste_msg(txt: str):
            _paste(txt)

        def _hotkey(*keys):
            events.append(("hotkey", keys))
            if keys == ("ctrl", "a") and active_target["target"] == "search_edit":
                pass

        def _press(k: str):
            events.append(("press", k))
            if k == "backspace" and active_target["target"] == "search_edit":
                state["query"] = ""

        transport = wac.WhatsAppDesktopTransport(
            desktop_factory=lambda: _FakeDesktop(),
            find_hwnd_fn=lambda: 12345,
            bring_front_fn=lambda _h: None,
            click_fn=_click,
            paste_fn=_paste,
            paste_message_fn=_paste_msg,
            hotkey_fn=_hotkey,
            press_fn=_press,
            sleep_fn=lambda _s: None,
        )

        ok, detail = transport.send_message_to("Rahul", "Hello Rahul!\nSee you at 6.")
        self.assertTrue(ok, detail)
        self.assertIn("Rahul", detail)
        self.assertEqual(state["sent_msgs"], [("Rahul Roy", "Hello Rahul!\nSee you at 6.")])
        # Search button & revealed search edit were BOTH clicked physically
        self.assertIn(("click", 56, 103), events)
        self.assertIn(("click", 205, 104), events)
        # Send button clicked cleanly
        self.assertIn(("click", 893, 671), events)

    def test_aborts_without_sending_when_chat_header_mismatches(self):
        comp_clicked = []
        edit_search = _FakeCtrl("Edit", "Search or start a new chat", (80, 86, 330, 122))
        hdr_wrong = _FakeCtrl("Text", "Someone Else", (430, 62, 650, 94))
        comp_box = _FakeCtrl("Edit", "Type a message", (420, 650, 860, 692))

        class _FakeWin:
            def rectangle(self):
                return _Rect(0, 0, 1000, 720)

            def descendants(self):
                return [edit_search, hdr_wrong, comp_box]

        transport = wac.WhatsAppDesktopTransport(
            desktop_factory=lambda: type("_D", (), {"window": lambda self, handle=None: _FakeWin()})(),
            find_hwnd_fn=lambda: 99,
            bring_front_fn=lambda _h: None,
            click_fn=lambda x, y: comp_clicked.append((x, y)),
            paste_fn=lambda _t: None,
            paste_message_fn=lambda _t: self.fail("Must never paste message into mismatched chat"),
            hotkey_fn=lambda *a: None,
            press_fn=lambda _k: None,
            sleep_fn=lambda _s: None,
        )

        ok, reason = transport.send_message_to("Mum", "Happy New Year")
        self.assertFalse(ok)
        self.assertIn("Someone Else", reason)
        self.assertFalse(any(y >= 600 for _, y in comp_clicked))

    def test_send_message_action_uses_verified_whatsapp_core(self):
        fake_transport = type(
            "_T",
            (),
            {"send_message_to": lambda self, r, m: (True, f"{r} Verified")},
        )()
        with patch.object(wac, "get", return_value=(fake_transport, "")):
            res = sm.send_message({"receiver": "Rahul", "message_text": "On my way", "platform": "WhatsApp"})
        self.assertIn("Message sent to Rahul Verified via WhatsApp.", res)

        fail_transport = type(
            "_TF",
            (),
            {"send_message_to": lambda self, r, m: (False, "Could not find contact in search")},
        )()
        with patch.object(wac, "get", return_value=(fail_transport, "")):
            res_fail = sm.send_message({"receiver": "Ghost", "message_text": "Hi", "platform": "WhatsApp"})
        self.assertIn("NOT sent on WhatsApp", res_fail)
        self.assertIn("Could not find contact", res_fail)


class TestWhatsAppWebDomFix(unittest.TestCase):
    def test_open_chat_clicks_collapsed_search_and_sends_reply(self):
        state = {"search_open": False, "search_val": "", "header": "Other Chat", "out": []}

        class _El:
            def __init__(self, kind: str, title: str = ""):
                self.kind = kind
                self.title = title

            def get_attribute(self, k: str):
                return self.title if k == "title" else None

            def inner_text(self):
                return self.title

            def query_selector(self, sel: str):
                if self.kind == "row" and "title" in sel:
                    return _El("title", self.title)
                return None

            def click(self):
                if self.kind == "search_btn":
                    state["search_open"] = True
                elif self.kind == "row":
                    state["header"] = self.title

        class _Keyboard:
            def __init__(self):
                self._buf = ""
                self._shift = False

            def press(self, key: str):
                if key == "Backspace":
                    state["search_val"] = ""
                elif key == "Enter" and self._buf:
                    if self._shift:
                        self._buf += "\n"
                    else:
                        state["out"].append(self._buf)
                        self._buf = ""

            def type(self, txt: str, delay: int = 0):
                if state["search_open"] and state["header"] == "Other Chat":
                    state["search_val"] += txt
                else:
                    self._buf += txt

            def down(self, k: str):
                if k == "Shift":
                    self._shift = True

            def up(self, k: str):
                if k == "Shift":
                    self._shift = False

        kb = _Keyboard()

        class _Page:
            url = "https://web.whatsapp.com"
            keyboard = kb

            def is_closed(self):
                return False

            def query_selector(self, sel: str):
                if "canvas" in sel:
                    return None
                if "header" in sel:
                    return _El("hdr", state["header"])
                if "button[aria-label*='Search']" in sel and not state["search_open"]:
                    return _El("search_btn")
                if "Search input textbox" in sel and state["search_open"]:
                    return _El("search_box")
                if "conversation-compose-box-input" in sel or "data-tab='10'" in sel:
                    return _El("composer")
                if "aria-label='Send'" in sel:
                    return _El("send_btn")
                return None

            def query_selector_all(self, sel: str):
                if "listitem" in sel and "ananya" in state["search_val"].lower():
                    return [_El("row", "Ananya Das")]
                if "selectable-text" in sel or "message-out" in sel:
                    return [_El("out", m) for m in state["out"]]
                return []

        page = _Page()
        # Wire Send button click cleanly
        orig_qs = page.query_selector

        class _SendEl(_El):
            def click(self):
                if kb._buf:
                    state["out"].append(kb._buf)
                    kb._buf = ""

        def _qs(sel: str):
            if "aria-label='Send'" in sel:
                return _SendEl("send_btn")
            return orig_qs(sel)

        page.query_selector = _qs

        watcher = wc.WhatsAppDesktopWatcher(notify_fn=lambda _m: None)
        watcher._page = page
        with patch.object(watcher, "_ensure_browser", return_value=page):
            ev = ar.InboundMessage(
                channel="whatsapp",
                contact_id="Ananya",
                contact_name="Ananya",
                thread_id="Ananya",
                message_id="m1",
                text="Hey are you free?",
            )
            ok, msg = watcher.send_dom_reply(ev, "Line one\nLine two", human_min_s=0.01, human_max_s=0.02)

        self.assertTrue(ok, msg)
        self.assertEqual(state["header"], "Ananya Das")
        self.assertEqual(state["out"], ["Line one\nLine two"])


if __name__ == "__main__":
    unittest.main()
