"""
core/confirm.py — a confirmation the model cannot forge.

Supports both binary CONFIRM / CANCEL confirmations (shutdown, restart, delete,
Wi-Fi toggle) and editable outbound-reply draft approvals (CONFIRM SEND / EDIT /
CANCEL) used by Gmail and WhatsApp auto-reply.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional
import uuid

TIMEOUT_SECONDS = 90.0
DRAFT_TIMEOUT_SECONDS = 180.0


@dataclass
class _Pending:
    key: str
    title: str
    detail: str
    run: Callable[[], str]
    at: float
    timeout_s: float = TIMEOUT_SECONDS
    is_draft: bool = False
    run_draft: Optional[Callable[[str], str]] = None
    on_cancel: Optional[Callable[[str], None]] = None
    timer: Optional[threading.Timer] = None


_pending: Optional[_Pending] = None
_lock = threading.Lock()

_show_cb: Optional[Callable[[str, str], None]] = None
_show_draft_cb: Optional[Callable[[dict], None]] = None
_hide_cb: Optional[Callable[[], None]] = None
_log_cb: Optional[Callable[[str], None]] = None


def bind(show, hide, log=None, show_draft=None) -> None:
    """Wire this module to the HUD. Called once from main.py at startup."""
    global _show_cb, _hide_cb, _log_cb, _show_draft_cb, _pending
    with _lock:
        if _pending and _pending.timer:
            _pending.timer.cancel()
        _pending = None
    _show_cb, _hide_cb, _log_cb, _show_draft_cb = show, hide, log, show_draft


def _log(msg: str) -> None:
    if _log_cb:
        try:
            _log_cb(msg)
        except Exception:
            pass


def request(
    key: str,
    title: str,
    detail: Optional[str] = None,
    run: Optional[Callable[[], str]] = None,
    *,
    timeout: Optional[float] = None,
) -> Any:
    """Park an action behind the HUD CONFIRM / CANCEL gate.

    Supports both async callback style ``request(key, title, detail, run) -> str``
    and synchronous boolean style ``request(title, detail, timeout=...) -> bool``.
    """
    global _pending

    if run is None:
        eff_title = str(key if detail is None else title)
        eff_detail = str(title if detail is None else detail)
        eff_key = f"sync_{uuid.uuid4().hex[:8]}" if detail is None else str(key)
        eff_to = float(TIMEOUT_SECONDS if timeout is None else timeout)
        if _show_cb is None:
            return False
        done_ev = threading.Event()
        accepted_box = {"ok": False}

        def _sync_ok() -> str:
            accepted_box["ok"] = True
            done_ev.set()
            return "Confirmed."

        def _sync_cancel(_reason: str) -> None:
            accepted_box["ok"] = False
            done_ev.set()

        new_pending = _Pending(
            key=eff_key,
            title=eff_title,
            detail=eff_detail,
            run=_sync_ok,
            at=time.monotonic(),
            timeout_s=eff_to,
            on_cancel=_sync_cancel,
        )

        def _expire_sync() -> None:
            global _pending
            with _lock:
                if _pending is not new_pending:
                    return
                _pending = None
            if _hide_cb:
                try:
                    _hide_cb()
                except Exception:
                    pass
            _sync_cancel("expired")

        tmr = threading.Timer(max(0.01, eff_to), _expire_sync)
        tmr.daemon = True
        new_pending.timer = tmr

        with _lock:
            if _pending and _pending.timer:
                _pending.timer.cancel()
            _pending = new_pending

        try:
            _show_cb(eff_title, eff_detail)
        except Exception:
            with _lock:
                if _pending is new_pending:
                    _pending = None
            return False

        tmr.start()
        _log(f"SYS: Awaiting confirmation — {eff_title}")
        done_ev.wait(timeout=eff_to + 1.5)
        return bool(accepted_box["ok"])

    if _show_cb is None:
        return (
            f"I cannot confirm '{title}' right now because the interface is "
            f"not available, so I have not done it."
        )

    eff_detail = str(detail or "")
    with _lock:
        if _pending and _pending.timer:
            _pending.timer.cancel()
        _pending = _Pending(
            key=key,
            title=title,
            detail=eff_detail,
            run=run,
            at=time.monotonic(),
            timeout_s=TIMEOUT_SECONDS,
        )

    try:
        _show_cb(title, eff_detail)
    except Exception as e:
        with _lock:
            _pending = None
        return f"Could not ask for confirmation: {e}. Nothing was done."

    _log(f"SYS: Awaiting confirmation — {title}")
    return (
        f"[CONFIRMATION_PENDING] I have put a confirmation on screen for: {title}. "
        f"Say ONE short sentence in the user's own language telling them you need "
        f"them to confirm it on the HUD before you do it. Do not claim it is done."
    )


def request_draft(
    key: Optional[str] = None,
    title: str = "",
    channel: str = "outbound",
    recipient: str = "",
    incoming_text: str = "",
    draft_text: str = "",
    run_draft: Optional[Callable[[str], str]] = None,
    on_cancel: Optional[Callable[[str], None]] = None,
    timeout_s: Optional[float] = None,
    *,
    initial_text: Optional[str] = None,
    timeout: Optional[float] = None,
) -> Any:
    """Park an outbound draft behind the HUD CONFIRM SEND / EDIT / CANCEL gate.

    Supports both async callback style (``run_draft`` provided -> returns ``str``)
    and synchronous approval style (``run_draft=None`` -> blocks and returns
    ``{"approved": bool, "text": str, "reason": str}``).
    """
    global _pending

    eff_draft = draft_text if draft_text else str(initial_text or "")
    eff_key = key or f"draft_{uuid.uuid4().hex[:10]}"
    eff_channel = (channel or "outbound").strip() or "outbound"
    eff_title = (title or f"CONFIRM {eff_channel.upper()}").strip()
    eff_to = (
        float(timeout_s)
        if timeout_s is not None
        else (float(timeout) if timeout is not None else DRAFT_TIMEOUT_SECONDS)
    )

    if run_draft is None:
        if _show_draft_cb is None and _show_cb is None:
            return {"approved": False, "text": "", "reason": "no_ui"}

        done_ev = threading.Event()
        outcome: dict[str, Any] = {"approved": False, "text": "", "reason": "cancelled"}

        def _sync_run(final_txt: str) -> str:
            outcome["approved"] = True
            outcome["text"] = (final_txt if final_txt else eff_draft).strip()
            outcome["reason"] = "approved"
            done_ev.set()
            return f"Approved: {eff_title}"

        def _sync_cancel(reason: str) -> None:
            outcome["approved"] = False
            outcome["text"] = ""
            outcome["reason"] = str(reason or "cancelled")
            done_ev.set()

        res_msg = request_draft(
            key=eff_key,
            title=eff_title,
            channel=eff_channel,
            recipient=recipient,
            incoming_text=incoming_text,
            draft_text=eff_draft,
            run_draft=_sync_run,
            on_cancel=_sync_cancel,
            timeout_s=eff_to,
        )
        if str(res_msg).startswith(("I cannot", "Could not")):
            return {"approved": False, "text": "", "reason": "ui_error"}
        done_ev.wait(timeout=eff_to + 1.5)
        return dict(outcome)

    if _show_draft_cb is None and _show_cb is None:
        if on_cancel:
            try:
                on_cancel("no_ui")
            except Exception:
                pass
        return (
            f"I cannot send the {eff_channel} reply to {recipient} because the HUD "
            f"confirmation interface is unavailable. Nothing was sent."
        )

    payload = {
        "key": eff_key,
        "title": eff_title,
        "channel": eff_channel,
        "recipient": recipient,
        "incoming": incoming_text,
        "draft": eff_draft,
        "reason": eff_title,
        "timeout_s": eff_to,
    }
    new_pending = _Pending(
        key=eff_key,
        title=eff_title,
        detail=f"[{eff_channel.upper()}] To: {recipient}\nIncoming: {incoming_text[:180]}\n\nDraft: {eff_draft}",
        run=lambda: run_draft(eff_draft),
        at=time.monotonic(),
        timeout_s=eff_to,
        is_draft=True,
        run_draft=run_draft,
        on_cancel=on_cancel,
    )

    def _auto_expire() -> None:
        global _pending
        with _lock:
            if _pending is not new_pending:
                return
            _pending = None
        if _hide_cb:
            try:
                _hide_cb()
            except Exception:
                pass
        _log(f"SYS: Confirmation expired (auto-cancelled) — {new_pending.title}")
        if new_pending.on_cancel:
            try:
                new_pending.on_cancel("expired")
            except Exception:
                pass

    tmr = threading.Timer(max(0.01, eff_to), _auto_expire)
    tmr.daemon = True
    new_pending.timer = tmr

    with _lock:
        if _pending and _pending.timer:
            _pending.timer.cancel()
        _pending = new_pending

    try:
        if _show_draft_cb is not None:
            _show_draft_cb(payload)
        elif _show_cb is not None:
            _show_cb(eff_title, (incoming_text[:140] + "\n\nDraft:\n" + eff_draft).strip())
    except Exception as e:
        with _lock:
            if _pending is new_pending:
                _pending = None
        if on_cancel:
            try:
                on_cancel("ui_error")
            except Exception:
                pass
        return f"Could not display draft confirmation: {e}. Nothing was sent."

    tmr.start()
    _log(f"SYS: Reply draft ready for approval — {eff_channel} → {recipient}")
    return (
        f"[CONFIRMATION_PENDING] I drafted a {eff_channel} reply to {recipient} on screen "
        f"for your approval. Review, edit, or confirm on the HUD before it sends."
    )


def resolve(accepted: bool, edited_text: Optional[str] = None) -> None:
    """Called ONLY by the UI when the user clicks CONFIRM / CONFIRM SEND or CANCEL."""
    global _pending

    with _lock:
        p, _pending = _pending, None
        if p and p.timer:
            p.timer.cancel()

    if _hide_cb:
        try:
            _hide_cb()
        except Exception:
            pass

    if p is None:
        return

    if time.monotonic() - p.at > p.timeout_s:
        _log(f"SYS: Confirmation expired — {p.title}")
        if p.on_cancel:
            try:
                p.on_cancel("expired")
            except Exception:
                pass
        return

    if not accepted:
        _log(f"SYS: Cancelled — {p.title}")
        if p.on_cancel:
            try:
                p.on_cancel("cancelled")
            except Exception:
                pass
        return

    def _worker():
        try:
            if p.is_draft and p.run_draft is not None:
                final_txt = edited_text if edited_text is not None else ""
                result = p.run_draft(final_txt) or "Sent."
            else:
                result = p.run() or "Done."
            _log(f"SYS: Confirmed — {p.title}. {result}")
        except Exception as e:
            _log(f"ERR: {p.title} failed — {e}")

    threading.Thread(
        target=_worker, daemon=True, name=f"confirm-{p.key}"
    ).start()


def pending_title() -> str:
    """'' when nothing is waiting. Lets callers avoid stacking banners."""
    with _lock:
        if _pending is None:
            return ""
        if time.monotonic() - _pending.at > _pending.timeout_s:
            return ""
        return _pending.title
