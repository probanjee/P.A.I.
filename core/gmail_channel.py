"""Gmail auto-reply channel: scoped OAuth, threaded reply builder, watcher, sender."""
from __future__ import annotations

import base64
from email.message import EmailMessage
from email.utils import parseaddr
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Callable, Optional

from core import auto_reply as ar


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


# Strict least-privilege scopes per auto-reply design §3 (never full mail.google.com)
GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
)
CREDENTIALS_PATH = _base_dir() / "config" / "gmail_credentials.json"
TOKEN_PATH = _base_dir() / "config" / "token_gmail.json"


def _restrict_token_perms(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def get_gmail_service(
    interactive_auth: bool = False,
    credentials_path: Path | None = None,
    token_path: Path | None = None,
):
    """Build authenticated Gmail API service, running desktop OAuth only if requested."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as e:
        raise RuntimeError(f"Gmail API dependencies missing: {e}")

    cpath = credentials_path or CREDENTIALS_PATH
    tpath = token_path or TOKEN_PATH
    creds = None

    if tpath.exists():
        creds = Credentials.from_authorized_user_file(str(tpath), list(GMAIL_SCOPES))

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not interactive_auth:
                if not cpath.exists():
                    raise RuntimeError(
                        f"Missing OAuth client file at {cpath}. Download Desktop App credentials "
                        "from Google Cloud Console and save there."
                    )
                raise RuntimeError(
                    "Gmail is not authenticated yet — run Gmail OAuth setup once to authorize."
                )
            if not cpath.exists():
                raise RuntimeError(
                    f"Missing OAuth client file at {cpath}. Place Google Cloud Desktop OAuth JSON there first."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(cpath), list(GMAIL_SCOPES))
            creds = flow.run_local_server(port=0)

        tpath.parent.mkdir(parents=True, exist_ok=True)
        tpath.write_text(creds.to_json(), encoding="utf-8")
        _restrict_token_perms(tpath)

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def normalize_reply_subject(subject: str) -> str:
    s = (subject or "").strip()
    if not s:
        return "Re:"
    if re.match(r"^re\s*:", s, re.IGNORECASE):
        return s
    return f"Re: {s}"


def build_threaded_reply_mime(
    to_addr: str,
    subject: str,
    body_text: str,
    source_message_id: str = "",
    source_references: str = "",
    thread_id: str = "",
) -> dict:
    """Build RFC-compliant Gmail API payload preserving Subject, In-Reply-To, References, threadId."""
    msg = EmailMessage()
    msg["To"] = to_addr
    msg["Subject"] = normalize_reply_subject(subject)
    refs_parts = [p for p in (source_references.strip(), source_message_id.strip()) if p]
    if source_message_id.strip():
        msg["In-Reply-To"] = source_message_id.strip()
    if refs_parts:
        # Preserve chain without duplicating tail Message-ID
        seen: list[str] = []
        for token in " ".join(refs_parts).split():
            if token not in seen:
                seen.append(token)
        msg["References"] = " ".join(seen)
    msg.set_content(body_text)

    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    payload = {"raw": raw_b64}
    if thread_id:
        payload["threadId"] = thread_id
    return payload


def verify_gmail_recipient(expected_email: str, actual_from_header: str) -> bool:
    _, exp_addr = parseaddr(expected_email)
    _, act_addr = parseaddr(actual_from_header)
    return bool(exp_addr and act_addr and exp_addr.strip().lower() == act_addr.strip().lower())


def _extract_plain_body(payload: dict) -> str:
    if not isinstance(payload, dict):
        return ""
    mime = str(payload.get("mimeType") or "")
    body_data = (payload.get("body") or {}).get("data")
    if body_data and mime.startswith("text/plain"):
        try:
            return base64.urlsafe_b64decode(body_data).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
    for part in (payload.get("parts") or []):
        res = _extract_plain_body(part)
        if res:
            return res
    if body_data:
        try:
            return base64.urlsafe_b64decode(body_data).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
    return ""


def _headers_map(headers: list[dict]) -> dict[str, str]:
    return {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in (headers or [])}


def _ensure_label_id(service, label_name: str) -> Optional[str]:
    if not label_name:
        return None
    try:
        res = service.users().labels().list(userId="me").execute()
        for lb in (res.get("labels") or []):
            if str(lb.get("name", "")).lower() == label_name.lower():
                return lb.get("id")
        created = service.users().labels().create(
            userId="me",
            body={
                "name": label_name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        ).execute()
        return created.get("id")
    except Exception:
        return None


def send_threaded_reply(
    service,
    event: ar.InboundMessage,
    reply_text: str,
    label_after_reply: str = "PAI/replied",
) -> tuple[bool, str]:
    """Re-verify recipient from live message metadata, then send threaded reply + label."""
    try:
        src = service.users().messages().get(
            userId="me", id=event.message_id, format="metadata",
            metadataHeaders=["From", "Subject", "Message-ID", "References"],
        ).execute()
        hdrs = _headers_map((src.get("payload") or {}).get("headers") or [])
        live_from = hdrs.get("from", "")
        if not verify_gmail_recipient(event.contact_id, live_from):
            return False, f"Recipient mismatch aborted send ({event.contact_id} != {live_from})."

        body = build_threaded_reply_mime(
            to_addr=event.contact_id,
            subject=hdrs.get("subject", event.subject),
            body_text=reply_text,
            source_message_id=hdrs.get("message-id", event.message_id_header),
            source_references=hdrs.get("references", event.references_header),
            thread_id=event.thread_id,
        )
        sent = service.users().messages().send(userId="me", body=body).execute()
        sent_id = sent.get("id", "")

        mod_body: dict = {"removeLabelIds": ["UNREAD"]}
        if label_after_reply:
            lid = _ensure_label_id(service, label_after_reply)
            if lid:
                mod_body["addLabelIds"] = [lid]
        service.users().messages().modify(userId="me", id=event.message_id, body=mod_body).execute()
        return True, f"Sent Gmail reply (id={sent_id}) in thread {event.thread_id}."
    except Exception as e:
        return False, f"Gmail send error: {e}"


class GmailWatcher:
    """Background polling watcher for Gmail unread inbox messages."""

    def __init__(self, notify_fn: Callable[[str], None] | None = None):
        self._notify = notify_fn or (lambda m: print(f"[Gmail] {m}"))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._dedupe = ar.DedupeStore()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> str:
        if self.running:
            return "Gmail watcher is already running."
        # Validate token before spawning loop so user gets immediate actionable feedback
        get_gmail_service(interactive_auth=False)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="GmailAutoReplyWatcher")
        self._thread.start()
        return "Gmail auto-reply watcher started."

    def stop(self) -> str:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        return "Gmail auto-reply watcher stopped."

    def poll_once(self) -> list[str]:
        cfg = ar.load_config()
        gcfg = cfg.get("gmail") or {}
        service = get_gmail_service(interactive_auth=False)
        res = service.users().messages().list(
            userId="me",
            q=gcfg.get("query", "is:unread in:inbox newer_than:1d"),
            maxResults=10,
        ).execute()
        msgs = res.get("messages") or []
        outcomes: list[str] = []
        for item in msgs:
            mid = str(item.get("id") or "")
            if not mid or self._dedupe.has_seen("gmail", mid):
                continue
            full = service.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = full.get("payload") or {}
            hdrs = _headers_map(payload.get("headers") or [])
            cname, caddr = parseaddr(hdrs.get("from", ""))
            event = ar.InboundMessage(
                channel="gmail",
                contact_id=caddr,
                contact_name=cname or caddr,
                thread_id=str(full.get("threadId") or ""),
                message_id=mid,
                text=_extract_plain_body(payload) or str(full.get("snippet") or ""),
                timestamp=str(full.get("internalDate") or ""),
                subject=hdrs.get("subject", ""),
                message_id_header=hdrs.get("message-id", ""),
                references_header=hdrs.get("references", ""),
            )
            dec = ar.evaluate_policy(event, cfg)
            if dec.action in ("ignore", "notify_only", "queue_morning"):
                ar.append_audit(dec.action, event, detail=dec.reason)
                if dec.action == "notify_only":
                    self._dedupe.mark("gmail", mid, dec.action)
                    self._notify(f"SYS: Gmail notice ({event.contact_name}): {dec.reason}")
                elif dec.action == "ignore":
                    self._dedupe.mark("gmail", mid, "ignore")
                outcomes.append(f"{mid}:{dec.action}")
                continue

            # Fetch recent thread messages (~5)
            thread_ctx: list[str] = []
            try:
                th = service.users().threads().get(userId="me", id=event.thread_id).execute()
                max_ctx = int(gcfg.get("max_thread_messages", 5))
                for tm in (th.get("messages") or [])[-max_ctx:]:
                    thdrs = _headers_map((tm.get("payload") or {}).get("headers") or [])
                    tbody = _extract_plain_body(tm.get("payload") or {}) or str(tm.get("snippet") or "")
                    thread_ctx.append(f"{thdrs.get('from', 'Unknown')}: {tbody[:260]}")
            except Exception:
                pass

            draft = ar.generate_reply_draft(event, persona=dec.persona, thread_messages=thread_ctx)
            label_after = str(gcfg.get("label_after_reply") or "PAI/replied")
            ar.stage_draft_for_approval(
                event=event,
                draft_text=draft,
                sender_fn=lambda ev, txt, s=service, lb=label_after: send_threaded_reply(s, ev, txt, lb),
                dedupe=self._dedupe,
                notify_fn=self._notify,
            )
            outcomes.append(f"{mid}:drafted")
        return outcomes

    def _loop(self) -> None:
        while not self._stop.is_set():
            cfg = ar.load_config()
            poll_s = max(15.0, float((cfg.get("gmail") or {}).get("poll_seconds", 90)))
            try:
                self.poll_once()
            except Exception as e:
                print(f"[GmailWatcher] Poll error: {e}")
            self._stop.wait(poll_s)
