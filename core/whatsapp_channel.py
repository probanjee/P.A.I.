"""WhatsApp Desktop-Only Automation channel via dedicated Playwright browser profile.

No WhatsApp Business API and no business phone number: automates WhatsApp Web in
PAI's persistent Chrome/Edge profile so the user's primary phone stays linked.
Requires explicit UI confirmation (`core/confirm.py`) before any send, verifies
the active chat header matches the recipient, and aborts on mismatch.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import random
import sys
import threading
import time
from typing import Callable, Optional

from core import auto_reply as ar


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


PROFILE_ROOT = _base_dir() / "config" / "whatsapp_web"


def verify_whatsapp_header(expected_contact: str, actual_header: str) -> bool:
    """Confirm open chat header matches the intended recipient (aborts on mismatch)."""
    exp = " ".join((expected_contact or "").strip().lower().split())
    act = " ".join((actual_header or "").strip().lower().split())
    if not exp or not act:
        return False
    return exp == act or exp in act or act in exp


class WhatsAppDesktopWatcher:
    """Persistent-browser Playwright WhatsApp Web watcher & gated DOM sender."""

    def __init__(self, notify_fn: Callable[[str], None] | None = None):
        self._notify = notify_fn or (lambda m: print(f"[WhatsApp] {m}"))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pw_lock = threading.RLock()
        self._pw = None
        self._ctx = None
        self._page = None
        self._dedupe = ar.DedupeStore()
        self._qr_notified = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _ensure_browser(self, browser_profile: str = "pai-whatsapp"):
        with self._pw_lock:
            if self._page is not None and not self._page.is_closed():
                return self._page
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as e:
                raise RuntimeError(f"Playwright is not installed: {e}")

            prof_dir = PROFILE_ROOT / (browser_profile or "pai-whatsapp")
            prof_dir.mkdir(parents=True, exist_ok=True)
            self._pw = sync_playwright().start()
            launched = None
            for channel in ("chrome", "msedge", None):
                try:
                    kw = {
                        "user_data_dir": str(prof_dir),
                        "headless": False,
                        "args": ["--disable-blink-features=AutomationControlled"],
                    }
                    if channel:
                        kw["channel"] = channel
                    launched = self._pw.chromium.launch_persistent_context(**kw)
                    break
                except Exception:
                    continue
            if launched is None:
                raise RuntimeError("Could not launch Chrome/Edge/Chromium for WhatsApp Web.")
            self._ctx = launched
            self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            if "web.whatsapp.com" not in (self._page.url or ""):
                self._page.goto("https://web.whatsapp.com", wait_until="domcontentloaded", timeout=30_000)
            return self._page

    def close_browser(self) -> None:
        with self._pw_lock:
            try:
                if self._ctx is not None:
                    self._ctx.close()
            except Exception:
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._page = None
            self._ctx = None
            self._pw = None

    def open_profile(self) -> str:
        cfg = ar.load_config()
        prof = str((cfg.get("whatsapp") or {}).get("browser_profile") or "pai-whatsapp")
        self._ensure_browser(prof)
        return (
            f"Opened PAI dedicated WhatsApp Web profile ('{prof}'). "
            "If the QR code is visible, link once from your phone — session persists across restarts."
        )

    def _is_qr_visible(self, page) -> bool:
        try:
            qr = page.query_selector("canvas[aria-label*='Scan'], div[data-ref] canvas")
            return qr is not None
        except Exception:
            return False

    def _read_active_header(self, page) -> str:
        for sel in ("header span[dir='auto'][title]", "#main header span[dir='auto']", "#main header"):
            try:
                el = page.query_selector(sel)
                if el:
                    txt = (el.get_attribute("title") or el.inner_text() or "").strip().splitlines()[0]
                    if txt:
                        return txt
            except Exception:
                continue
        return ""

    def _open_chat_by_name(self, page, contact: str) -> bool:
        cur = self._read_active_header(page)
        if verify_whatsapp_header(contact, cur):
            return True

        # Ensure search bar is visible (some layouts collapse it under a Search button)
        search_box = None
        for sel in (
            "div[contenteditable='true'][data-tab='3']",
            "div[role='textbox'][aria-label*='Search']",
            "div[aria-label='Search input textbox']",
            "input[aria-label*='Search']",
            "#side div[contenteditable='true']",
        ):
            search_box = page.query_selector(sel)
            if search_box:
                break

        if search_box is None:
            for btn_sel in ("button[aria-label*='Search']", "button[aria-label*='New chat']"):
                btn = page.query_selector(btn_sel)
                if btn:
                    btn.click()
                    time.sleep(0.35)
                    break
            for sel in (
                "div[contenteditable='true'][data-tab='3']",
                "div[role='textbox'][aria-label*='Search']",
                "div[aria-label='Search input textbox']",
                "input[aria-label*='Search']",
                "#side div[contenteditable='true']",
            ):
                search_box = page.query_selector(sel)
                if search_box:
                    break

        if search_box is None:
            # Universal WhatsApp Web search shortcut fallback
            page.keyboard.press("Control+Alt+Slash")
            time.sleep(0.35)
        else:
            search_box.click()
            time.sleep(0.15)
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            page.keyboard.type(contact, delay=22)

        time.sleep(0.95)

        # Click the best matching contact row in sidebar results directly instead of blind Enter
        exp = " ".join((contact or "").strip().lower().split())
        best_row = None
        best_rank = 0
        for row in (page.query_selector_all("#pane-side div[role='listitem'], #pane-side div[role='row'], div[role='listitem']") or []):
            try:
                title_el = row.query_selector("span[dir='auto'][title]")
                txt = (
                    (title_el.get_attribute("title") if title_el else "")
                    or row.inner_text()
                    or ""
                ).strip()
                norm_txt = " ".join(txt.lower().split())
                if not norm_txt:
                    continue
                if norm_txt == exp or norm_txt.splitlines()[0] == exp:
                    best_row = row
                    best_rank = 3
                    break
                if verify_whatsapp_header(contact, txt) and best_rank < 2:
                    best_row = row
                    best_rank = 2
            except Exception:
                continue

        if best_row is not None:
            best_row.click()
        else:
            page.keyboard.press("ArrowDown")
            time.sleep(0.15)
            page.keyboard.press("Enter")
        time.sleep(0.8)
        return verify_whatsapp_header(contact, self._read_active_header(page))

    def send_dom_reply(
        self,
        event: ar.InboundMessage,
        reply_text: str,
        human_min_s: float = 0.6,
        human_max_s: float = 1.4,
    ) -> tuple[bool, str]:
        """Verify header matches approved contact, human-pace typing, verify bubble sent."""
        with self._pw_lock:
            try:
                cfg = ar.load_config()
                prof = str((cfg.get("whatsapp") or {}).get("browser_profile") or "pai-whatsapp")
                page = self._ensure_browser(prof)
                if self._is_qr_visible(page):
                    return False, "WhatsApp Web is logged out (QR screen visible). Link device first."

                if not self._open_chat_by_name(page, event.contact_name or event.contact_id):
                    actual = self._read_active_header(page)
                    return False, (
                        f"Recipient mismatch aborted send: expected '{event.contact_name}', "
                        f"header showed '{actual}'."
                    )

                actual_hdr = self._read_active_header(page)
                if not verify_whatsapp_header(event.contact_name or event.contact_id, actual_hdr):
                    return False, (
                        f"Recipient mismatch aborted send: expected '{event.contact_name}', "
                        f"header showed '{actual_hdr}'."
                    )

                time.sleep(random.uniform(max(0.2, human_min_s), max(human_min_s + 0.1, human_max_s)))
                composer = None
                for sel in (
                    "#main footer div[contenteditable='true'][data-tab='10']",
                    "#main footer div[role='textbox']",
                    "#main footer div[contenteditable='true']",
                    "[data-testid='conversation-compose-box-input']",
                ):
                    composer = page.query_selector(sel)
                    if composer:
                        break
                if composer is None:
                    return False, "Could not locate WhatsApp message input box."

                pre_count = len(page.query_selector_all("#main div.message-out") or [])
                composer.click()
                lines = (reply_text or "").splitlines() or [reply_text]
                for idx, line in enumerate(lines):
                    if line:
                        page.keyboard.type(line, delay=random.randint(14, 34))
                    if idx < len(lines) - 1:
                        page.keyboard.down("Shift")
                        page.keyboard.press("Enter")
                        page.keyboard.up("Shift")
                        time.sleep(0.05)

                time.sleep(random.uniform(0.25, 0.55))
                send_btn = page.query_selector("#main footer button[aria-label='Send'], #main footer span[data-icon='send']")
                if send_btn is not None:
                    send_btn.click()
                else:
                    page.keyboard.press("Enter")
                time.sleep(0.75)

                # Confirm the sent bubble appears in this open chat
                outs = page.query_selector_all("#main div.message-out span.selectable-text") or []
                outs_boxes = page.query_selector_all("#main div.message-out") or []
                last_out = outs[-1].inner_text().strip() if outs else ""
                head = (reply_text.splitlines()[0][:24] if reply_text else "").strip()
                if len(outs_boxes) > pre_count or (head and head in last_out):
                    return True, f"Sent WhatsApp message to {actual_hdr}."
                return False, "Typed text could not be confirmed in outgoing bubble."
            except Exception as e:
                return False, f"WhatsApp desktop send failed: {e}"

    def _poll_dom_once(self) -> list[str]:
        cfg = ar.load_config()
        wcfg = cfg.get("whatsapp") or {}
        prof = str(wcfg.get("browser_profile") or "pai-whatsapp")
        outcomes: list[str] = []

        with self._pw_lock:
            page = self._ensure_browser(prof)
            if self._is_qr_visible(page):
                if not self._qr_notified:
                    self._qr_notified = True
                    self._notify("SYS: WhatsApp Web shows QR screen — scan from phone to link PAI browser profile.")
                return ["qr_required"]
            self._qr_notified = False

            # Locate unread chat rows in sidebar
            unread_rows = page.query_selector_all("div[role='listitem']:has(span[aria-label*='unread'])")
            for row in unread_rows[:4]:
                title_el = row.query_selector("span[dir='auto'][title]")
                cname = (title_el.get_attribute("title") or "").strip() if title_el else ""
                if not cname:
                    continue
                row.click()
                time.sleep(0.6)
                hdr = self._read_active_header(page) or cname
                is_group = bool(page.query_selector("#main header span[data-icon='default-group']"))

                # Back off if the last message in view is already outgoing (user active)
                last_msg_out = page.query_selector_all("#main div.message-out")
                all_msgs = page.query_selector_all("#main div.message-in, #main div.message-out")
                if all_msgs and last_msg_out and all_msgs[-1] == last_msg_out[-1]:
                    continue

                ins = page.query_selector_all("#main div.message-in span.selectable-text")
                recent = [el.inner_text().strip() for el in ins[-5:] if el.inner_text().strip()]
                if not recent:
                    continue
                latest = recent[-1]
                mid = hashlib.sha256(f"{hdr}:{latest}".encode("utf-8", errors="ignore")).hexdigest()[:20]
                if self._dedupe.has_seen("whatsapp", mid):
                    continue

                ev = ar.InboundMessage(
                    channel="whatsapp",
                    contact_id=hdr,
                    contact_name=hdr,
                    thread_id=hdr,
                    message_id=mid,
                    text=latest,
                    is_group=is_group,
                )
                dec = ar.evaluate_policy(ev, cfg)
                if dec.action in ("ignore", "notify_only", "queue_morning"):
                    ar.append_audit(dec.action, ev, detail=dec.reason)
                    self._dedupe.mark("whatsapp", mid, dec.action)
                    if dec.action == "notify_only":
                        self._notify(f"SYS: WhatsApp notice ({hdr}): {dec.reason}")
                    outcomes.append(f"{hdr}:{dec.action}")
                    continue

                draft = ar.generate_reply_draft(ev, persona=dec.persona, thread_messages=recent)
                ar.stage_draft_for_approval(
                    event=ev,
                    draft_text=draft,
                    sender_fn=lambda e, txt: self.send_dom_reply(
                        e,
                        txt,
                        float(wcfg.get("human_delay_min_s", 0.6)),
                        float(wcfg.get("human_delay_max_s", 1.4)),
                    ),
                    dedupe=self._dedupe,
                    notify_fn=self._notify,
                )
                outcomes.append(f"{hdr}:drafted")
        return outcomes

    def start(self) -> str:
        if self.running:
            return "WhatsApp desktop watcher is already running."
        self.open_profile()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WhatsAppDesktopWatcher")
        self._thread.start()
        return "WhatsApp desktop watcher started (approval-gated)."

    def stop(self) -> str:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        return "WhatsApp desktop watcher stopped."

    def _loop(self) -> None:
        while not self._stop.is_set():
            cfg = ar.load_config()
            poll_s = max(3.0, float((cfg.get("whatsapp") or {}).get("poll_seconds", 5)))
            try:
                self._poll_dom_once()
            except Exception as e:
                print(f"[WhatsAppWatcher] Poll error: {e}")
            self._stop.wait(poll_s)
