"""Gmail auto-reply plugin: scoped OAuth watcher, threaded draft approval, & Christmas lines."""
from __future__ import annotations

import time
from typing import Optional

from core import auto_reply as ar
from core import gmail_channel as gc

_WATCHER: Optional[gc.GmailWatcher] = None

PLUGIN_SETTINGS = {
    "namespace": "gmail_reply",
    "title": "GMAIL AUTO-REPLY (APPROVAL-GATED)",
    "fields": [
        {"key": "poll_seconds", "label": "Poll interval (seconds)", "type": "text", "default": "90"},
        {"key": "label_after_reply", "label": "Gmail label after send", "type": "text", "default": "PAI/replied"},
        {"key": "quiet_hours", "label": "Respect quiet hours (23:00-07:00)", "type": "bool", "default": False},
    ],
}

PLUGIN = {
    "name": "gmail_reply",
    "description": (
        "Manages approval-gated Gmail auto-reply and seasonal P.A.I. Christmas greetings. "
        "Supports starting/stopping the inbox watcher, connecting scoped Gmail OAuth, "
        "drafting threaded replies (behind HUD CONFIRM SEND / EDIT / CANCEL), adding allowlisted contacts, "
        "reading the redacted audit log, and formatting/drafting P.A.I. Christmas Protocol messages."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "connect_oauth",
                    "start_watcher",
                    "stop_watcher",
                    "poll_now",
                    "draft_reply",
                    "christmas_greeting",
                    "allowlist_add",
                    "audit_log",
                ],
                "description": "Operation to perform for Gmail auto-reply.",
            },
            "recipient": {
                "type": "STRING",
                "description": "Recipient email address (or name) for draft_reply / allowlist / christmas_greeting.",
            },
            "incoming_text": {
                "type": "STRING",
                "description": "Incoming email text to draft a reply for (used by draft_reply).",
            },
            "subject": {
                "type": "STRING",
                "description": "Email subject line (default: Hello from Prosun / P.A.I.).",
            },
            "persona": {
                "type": "STRING",
                "enum": ["prosun", "pai", "formal"],
                "description": "Reply persona voice (default: prosun).",
            },
            "christmas_variant": {
                "type": "STRING",
                "enum": ["general", "friend", "family", "reply"],
                "description": "P.A.I. Christmas Protocol template variant.",
            },
            "recipient_name": {
                "type": "STRING",
                "description": "Optional recipient display name for personalized Christmas greeting.",
            },
        },
        "required": ["action"],
    },
}


def _get_watcher(player=None) -> gc.GmailWatcher:
    global _WATCHER
    if _WATCHER is None:
        notify = (lambda msg: player.write_log(msg)) if (player and hasattr(player, "write_log")) else None
        _WATCHER = gc.GmailWatcher(notify_fn=notify)
    return _WATCHER


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "status").strip().lower()
    recipient = str(params.get("recipient") or "").strip()
    persona = str(params.get("persona") or "prosun").strip().lower()

    try:
        if action == "status":
            w = _get_watcher(player)
            creds_ok = gc.CREDENTIALS_PATH.exists()
            tok_ok = gc.TOKEN_PATH.exists()
            cfg = ar.load_config()
            return (
                f"Gmail watcher: {'running' if w.running else 'stopped'} | "
                f"OAuth credentials: {'present' if creds_ok else 'missing'} | "
                f"Token: {'authorized' if tok_ok else 'not authorized'} | "
                f"Allowlist entries: {len(cfg.get('allowlist') or [])}."
            )

        if action == "connect_oauth":
            gc.get_gmail_service(interactive_auth=True)
            return f"Gmail OAuth authorized cleanly. Token stored at {gc.TOKEN_PATH}."

        if action == "start_watcher":
            return _get_watcher(player).start()

        if action == "stop_watcher":
            return _get_watcher(player).stop()

        if action == "poll_now":
            res = _get_watcher(player).poll_once()
            return f"Gmail poll complete: {', '.join(res) if res else 'no new matching messages'}."

        if action == "allowlist_add":
            if not recipient:
                return "Specify recipient email or domain (e.g. '@company.com') to allowlist."
            cfg = ar.load_config()
            al = list(cfg.get("allowlist") or [])
            al.append({"channel": "gmail", "contact": recipient, "persona": persona})
            cfg["allowlist"] = al
            ar.save_config(cfg)
            return f"Added {recipient} to Gmail allowlist with persona '{persona}'."

        if action == "audit_log":
            items = [r for r in ar.read_audit_log(limit=25) if r.get("channel") == "gmail"]
            if not items:
                return "No Gmail auto-reply audit events recorded yet."
            lines = [f"[{it['ts']}] {it['status']} -> {it['contact_name']}: {it['detail'] or it['draft_redacted'][:80]}" for it in items[-8:]]
            text = "\n".join(lines)
            if player and hasattr(player, "show_content"):
                player.show_content("GMAIL AUTO-REPLY AUDIT", text)
            return text

        if action == "christmas_greeting":
            variant = str(params.get("christmas_variant") or "general").strip().lower()
            rname = str(params.get("recipient_name") or "").strip()
            line = ar.format_christmas_line(variant, rname)
            if not recipient:
                all_lines = "\n\n".join(
                    f"[{k.upper()}]\n{v}" for k, v in ar.CHRISTMAS_PROTOCOL_LINES.items()
                )
                if player and hasattr(player, "show_content"):
                    player.show_content("P.A.I. CHRISTMAS PROTOCOL LINES", all_lines)
                return f"Prepared P.A.I. Christmas line ({variant}): {line}"
            ev = ar.InboundMessage(
                channel="gmail",
                contact_id=recipient,
                contact_name=rname or recipient,
                thread_id="",
                message_id=f"xmas_{int(time.time())}",
                text="(Outgoing P.A.I. Christmas Protocol wish requested by user)",
                subject=str(params.get("subject") or "P.A.I. Christmas Transmission"),
            )
            def _send_direct(e, final_txt):
                svc = gc.get_gmail_service(interactive_auth=False)
                mime = gc.build_threaded_reply_mime(e.contact_id, e.subject, final_txt)
                sent = svc.users().messages().send(userId="me", body=mime).execute()
                return True, f"Sent Gmail Christmas wish (id={sent.get('id', '')})."

            return ar.stage_draft_for_approval(ev, line, _send_direct)

        if action == "draft_reply":
            if not recipient:
                return "Specify recipient email address for draft_reply."
            inc = str(params.get("incoming_text") or "").strip()
            if not inc:
                return "Provide incoming_text to draft a Gmail reply for."
            ev = ar.InboundMessage(
                channel="gmail",
                contact_id=recipient,
                contact_name=str(params.get("recipient_name") or recipient),
                thread_id="",
                message_id=f"manual_{int(time.time())}",
                text=inc,
                subject=str(params.get("subject") or "Re: Follow-up"),
            )
            draft = ar.generate_reply_draft(ev, persona=persona)
            def _send_manual(e, final_txt):
                svc = gc.get_gmail_service(interactive_auth=False)
                mime = gc.build_threaded_reply_mime(e.contact_id, e.subject, final_txt)
                sent = svc.users().messages().send(userId="me", body=mime).execute()
                return True, f"Sent Gmail reply (id={sent.get('id', '')})."

            return ar.stage_draft_for_approval(ev, draft, _send_manual)

        return f"Unknown gmail_reply action: {action}"
    except Exception as e:
        return f"Gmail auto-reply error: {e}"
