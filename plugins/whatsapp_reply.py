"""WhatsApp desktop-automation auto-reply plugin + P.A.I. Christmas Protocol."""
from __future__ import annotations

import time
from typing import Optional

from core import auto_reply as ar
from core import whatsapp_channel as wc

_WATCHER: Optional[wc.WhatsAppDesktopWatcher] = None

PLUGIN_SETTINGS = {
    "namespace": "whatsapp_reply",
    "title": "WHATSAPP DESKTOP AUTO-REPLY (APPROVAL-GATED)",
    "fields": [
        {"key": "browser_profile", "label": "Dedicated Chrome/Edge profile", "type": "text", "default": "pai-whatsapp"},
        {"key": "poll_seconds", "label": "Poll interval (seconds)", "type": "text", "default": "5"},
        {"key": "groups", "label": "Group policy (notify-only / allow)", "type": "text", "default": "notify-only"},
    ],
}

PLUGIN = {
    "name": "whatsapp_reply",
    "description": (
        "Manages desktop-only WhatsApp Web auto-reply via a dedicated Playwright browser profile "
        "(no WhatsApp Business API, no business number) and approval-gated P.A.I. Christmas Protocol greetings. "
        "Supports opening the dedicated browser profile for one-time QR linking, starting/stopping the unread watcher, "
        "drafting replies behind HUD CONFIRM SEND / EDIT / CANCEL, verifying recipient header before send, and viewing audit logs."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "open_browser_profile",
                    "start_watcher",
                    "stop_watcher",
                    "poll_now",
                    "draft_reply",
                    "christmas_greeting",
                    "allowlist_add",
                    "audit_log",
                ],
                "description": "Operation to perform for desktop WhatsApp Web auto-reply.",
            },
            "contact": {
                "type": "STRING",
                "description": "Contact name/number matching the WhatsApp chat header.",
            },
            "incoming_text": {
                "type": "STRING",
                "description": "Incoming message text (for draft_reply).",
            },
            "persona": {
                "type": "STRING",
                "enum": ["prosun", "pai", "formal"],
                "description": "Persona voice for drafting (default: pai).",
            },
            "christmas_variant": {
                "type": "STRING",
                "enum": ["general", "friend", "family", "reply"],
                "description": "P.A.I. Christmas Protocol line variant.",
            },
        },
        "required": ["action"],
    },
}


def _get_watcher(player=None) -> wc.WhatsAppDesktopWatcher:
    global _WATCHER
    if _WATCHER is None:
        notify = (lambda msg: player.write_log(msg)) if (player and hasattr(player, "write_log")) else None
        _WATCHER = wc.WhatsAppDesktopWatcher(notify_fn=notify)
    return _WATCHER


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "status").strip().lower()
    contact = str(params.get("contact") or "").strip()
    persona = str(params.get("persona") or "pai").strip().lower()

    try:
        if action == "status":
            w = _get_watcher(player)
            cfg = ar.load_config()
            wcfg = cfg.get("whatsapp") or {}
            prof = str(wcfg.get("browser_profile") or "pai-whatsapp")
            prof_exists = (wc.PROFILE_ROOT / prof).exists()
            return (
                f"WhatsApp desktop watcher: {'running' if w.running else 'stopped'} | "
                f"Route: desktop-whatsapp-web | Profile '{prof}': "
                f"{'initialized' if prof_exists else 'not linked yet'} | "
                f"Groups: {wcfg.get('groups', 'notify-only')}."
            )

        if action == "open_browser_profile":
            return _get_watcher(player).open_profile()

        if action == "start_watcher":
            return _get_watcher(player).start()

        if action == "stop_watcher":
            return _get_watcher(player).stop()

        if action == "poll_now":
            res = _get_watcher(player)._poll_dom_once()
            return f"WhatsApp poll complete: {', '.join(res) if res else 'no new matching messages'}."

        if action == "allowlist_add":
            if not contact:
                return "Specify contact name/number (or 'all') to add to WhatsApp allowlist."
            cfg = ar.load_config()
            al = list(cfg.get("allowlist") or [])
            al.append({"channel": "whatsapp", "contact": contact, "persona": persona})
            cfg["allowlist"] = al
            ar.save_config(cfg)
            return f"Added {contact} to WhatsApp allowlist with persona '{persona}'."

        if action == "audit_log":
            items = [r for r in ar.read_audit_log(limit=25) if r.get("channel") == "whatsapp"]
            if not items:
                return "No WhatsApp auto-reply audit events recorded yet."
            lines = [f"[{it['ts']}] {it['status']} -> {it['contact_name']}: {it['detail'] or it['draft_redacted'][:80]}" for it in items[-8:]]
            text = "\n".join(lines)
            if player and hasattr(player, "show_content"):
                player.show_content("WHATSAPP AUTO-REPLY AUDIT", text)
            return text

        if action == "christmas_greeting":
            variant = str(params.get("christmas_variant") or "general").strip().lower()
            line = ar.format_christmas_line(variant, contact)
            if not contact:
                all_lines = "\n\n".join(
                    f"[{k.upper()}]\n{v}" for k, v in ar.CHRISTMAS_PROTOCOL_LINES.items()
                )
                if player and hasattr(player, "show_content"):
                    player.show_content("P.A.I. CHRISTMAS PROTOCOL LINES", all_lines)
                return f"P.A.I. Christmas line ({variant}): {line}"

            w = _get_watcher(player)
            ev = ar.InboundMessage(
                channel="whatsapp",
                contact_id=contact,
                contact_name=contact,
                thread_id=contact,
                message_id=f"xmas_{int(time.time())}",
                text="(Outgoing P.A.I. Christmas Protocol wish requested by user)",
            )
            return ar.stage_draft_for_approval(ev, line, w.send_dom_reply)

        if action == "draft_reply":
            if not contact:
                return "Specify WhatsApp contact name for draft_reply."
            inc = str(params.get("incoming_text") or "").strip()
            if not inc:
                return "Provide incoming_text to draft a WhatsApp reply for."
            w = _get_watcher(player)
            ev = ar.InboundMessage(
                channel="whatsapp",
                contact_id=contact,
                contact_name=contact,
                thread_id=contact,
                message_id=f"manual_{int(time.time())}",
                text=inc,
            )
            draft = ar.generate_reply_draft(ev, persona=persona)
            return ar.stage_draft_for_approval(ev, draft, w.send_dom_reply)

        return f"Unknown whatsapp_reply action: {action}"
    except Exception as e:
        return f"WhatsApp auto-reply error: {e}"
