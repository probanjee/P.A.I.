"""Core Auto-Reply pipeline: policy filter, persona + Christmas protocol drafter,
confirmation gate integration, dedupe persistence, and redacted audit log.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time as dtime
import json
from pathlib import Path
import re
import sys
import threading
from typing import Any, Callable, Optional

from core import confirm as confirm_gate


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


CONFIG_PATH = _base_dir() / "config" / "auto_reply.json"
AUDIT_LOG_PATH = _base_dir() / "memory" / "auto_reply_audit.jsonl"
DEDUPE_PATH = _base_dir() / "memory" / "auto_reply_seen.json"
_LOCK = threading.RLock()

# Exact lines from pai-christmas-lines-2026-12-24.md (in dramatic P.A.I. voice)
CHRISTMAS_PROTOCOL_LINES: dict[str, str] = {
    "general": (
        "Seasonal protocol activated. This unit transmits Christmas greetings on behalf of the creator. "
        "May your systems remain stable, your battery remain charged, and your cake supply remain uninterrupted. "
        "Merry Christmas."
    ),
    "friend": (
        "Warning: festive transmission incoming. The creator has authorised one (1) Merry Christmas. "
        "Additional greetings will require security clearance. Consume cake. Do not question the protocol."
    ),
    "family": (
        "Message from the creator, delivered through this unit: Merry Christmas. Distance noted. "
        "Connection remains active. He wishes you health, peace, and a table full of people you love."
    ),
    "reply": (
        "Greeting received and logged with gratitude. Reciprocal protocol engaged: "
        "Merry Christmas to you as well. May the coming year execute without errors."
    ),
}

_NOREPLY_PATTERNS = (
    "no-reply",
    "noreply",
    "do-not-reply",
    "donotreply",
    "mailer-daemon",
    "notifications@",
    "newsletter",
    "automated@",
    "bounces@",
)

_DEFAULT_SENSITIVE_KEYWORDS = (
    "otp",
    "one time password",
    "one-time password",
    "password",
    "verification code",
    "security code",
    "passcode",
    "cvv",
    "payment link",
    "bank details",
    "account number",
    "reset your password",
)

_HIGH_STAKES_RE = re.compile(
    r"\b(\$|rs\.?|inr|usd|eur|transfer|pay|invoice|deadline|contract|agreement|"
    r"address|ssn|aadhaar|pan\b|passport|bank|upi|password|otp|pin\b|attach(ed|ment))\b",
    re.IGNORECASE,
)

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(otp|code|pin|password|passcode|token)\s*[:=#-]?\s*([A-Za-z0-9_\-]{4,32})"), r"\1: [REDACTED]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[REDACTED_CARD]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*"), r"\1[REDACTED]"),
    (re.compile(r"\b(?=[A-Z0-9]*\d)\d{5,8}\b"), "[REDACTED_CODE]"),
)

_DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "quiet_hours": {"enabled": False, "start": "23:00", "end": "07:00"},
    "gmail": {
        "poll_seconds": 90,
        "label_after_reply": "PAI/replied",
        "query": "is:unread in:inbox newer_than:1d",
        "max_thread_messages": 5,
    },
    "whatsapp": {
        "route": "desktop-whatsapp-web",
        "browser_profile": "pai-whatsapp",
        "poll_seconds": 5,
        "groups": "notify-only",
        "human_delay_min_s": 0.6,
        "human_delay_max_s": 1.4,
    },
    "allowlist": [
        {"channel": "whatsapp", "contact": "all", "persona": "pai"},
    ],
    "draft_keywords": list(_DEFAULT_SENSITIVE_KEYWORDS),
}


@dataclass
class InboundMessage:
    channel: str
    contact_id: str
    contact_name: str
    thread_id: str
    message_id: str
    text: str
    timestamp: str = ""
    subject: str = ""
    message_id_header: str = ""
    references_header: str = ""
    is_group: bool = False
    is_from_me: bool = False
    attachments: list[str] = field(default_factory=list)


@dataclass
class PolicyDecision:
    action: str          # "draft" | "notify_only" | "ignore" | "queue_morning"
    reason: str
    persona: str = "prosun"


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or CONFIG_PATH
    cfg = json.loads(json.dumps(_DEFAULT_CONFIG))
    if path.exists():
        try:
            user_cfg = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(user_cfg, dict):
                for k, v in user_cfg.items():
                    if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                        cfg[k].update(v)
                    else:
                        cfg[k] = v
        except Exception as e:
            print(f"[AutoReply] Config read error: {e}")
    return cfg


def save_config(cfg: dict[str, Any], config_path: Path | None = None) -> None:
    path = config_path or CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def redact_sensitive(text: str) -> str:
    s = str(text or "")
    for pat, repl in _REDACT_PATTERNS:
        s = pat.sub(repl, s)
    return s


def append_audit(
    status: str,
    event: InboundMessage,
    *,
    draft_text: str = "",
    detail: str = "",
    audit_path: Path | None = None,
) -> None:
    path = audit_path or AUDIT_LOG_PATH
    record = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "channel": event.channel,
        "contact_id": event.contact_id,
        "contact_name": event.contact_name,
        "thread_id": event.thread_id,
        "message_id": event.message_id,
        "incoming_redacted": redact_sensitive(event.text[:400]),
        "draft_redacted": redact_sensitive(draft_text[:600]) if draft_text else "",
        "detail": redact_sensitive(detail[:240]) if detail else "",
    }
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_audit_log(limit: int = 20, audit_path: Path | None = None) -> list[dict]:
    path = audit_path or AUDIT_LOG_PATH
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[dict] = []
    for ln in lines[-max(1, int(limit)):]:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


class DedupeStore:
    """Persists handled/cancelled message IDs so restarts never re-draft them."""

    def __init__(self, path: Path | None = None):
        self.path = path or DEDUPE_PATH
        self._lock = threading.RLock()
        self._seen: dict[str, dict[str, str]] = self._load()

    def _key(self, channel: str, message_id: str) -> str:
        return f"{channel.strip().lower()}::{message_id.strip()}"

    def _load(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Keep most recent 2,000 entries bounded cleanly
        if len(self._seen) > 2000:
            items = list(self._seen.items())[-2000:]
            self._seen = dict(items)
        self.path.write_text(json.dumps(self._seen, indent=2), encoding="utf-8")

    def has_seen(self, channel: str, message_id: str) -> bool:
        with self._lock:
            return self._key(channel, message_id) in self._seen

    def mark(self, channel: str, message_id: str, outcome: str) -> None:
        if not message_id:
            return
        with self._lock:
            self._seen[self._key(channel, message_id)] = {
                "outcome": outcome,
                "at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save()


def _parse_hhmm(raw: str) -> dtime | None:
    try:
        hh, mm = str(raw).strip().split(":")
        return dtime(int(hh), int(mm))
    except Exception:
        return None


def in_quiet_hours(cfg: dict[str, Any], now_dt: datetime | None = None) -> bool:
    qh = cfg.get("quiet_hours") or {}
    if not qh.get("enabled", False):
        return False
    start = _parse_hhmm(qh.get("start", "23:00"))
    end = _parse_hhmm(qh.get("end", "07:00"))
    if start is None or end is None:
        return False
    cur = (now_dt or datetime.now()).time()
    if start <= end:
        return start <= cur < end
    return cur >= start or cur < end


def _match_allowlist(event: InboundMessage, cfg: dict[str, Any]) -> dict[str, Any] | None:
    ch = event.channel.strip().lower()
    cid = event.contact_id.strip().lower()
    cname = event.contact_name.strip().lower()
    best: dict[str, Any] | None = None
    for entry in (cfg.get("allowlist") or []):
        if not isinstance(entry, dict):
            continue
        ech = str(entry.get("channel") or "").strip().lower()
        if ech not in (ch, "all", "*"):
            continue
        target = str(entry.get("contact") or "").strip().lower()
        if not target:
            continue
        if target in ("all", "*"):
            if best is None:
                best = entry
            continue
        if target.startswith("@") and (cid.endswith(target) or f"@{cname}".endswith(target)):
            return entry
        if target == cid or target == cname or (cid and target in cid):
            return entry
    return best


def check_outbound_safety(draft_text: str) -> list[str]:
    """Flag high-stakes commitments / personal details (always gated by confirm)."""
    flags: list[str] = []
    if _HIGH_STAKES_RE.search(draft_text or ""):
        flags.append("high_stakes_content_requires_explicit_approval")
    return flags


def evaluate_policy(
    event: InboundMessage,
    cfg: dict[str, Any],
    now_dt: datetime | None = None,
) -> PolicyDecision:
    """Pure-rule policy evaluation BEFORE any LLM call."""
    if not cfg.get("enabled", True):
        return PolicyDecision("ignore", "auto_reply_disabled")

    if event.is_from_me:
        return PolicyDecision("ignore", "outgoing_from_self")

    wa_cfg = cfg.get("whatsapp") or {}
    if event.channel.lower() == "whatsapp" and event.is_group:
        if str(wa_cfg.get("groups", "notify-only")).lower() != "allow":
            return PolicyDecision("notify_only", "group_chat_notify_only")

    sender_l = f"{event.contact_id} {event.contact_name} {event.subject}".lower()
    if any(pat in sender_l for pat in _NOREPLY_PATTERNS):
        return PolicyDecision("ignore", "automated_or_noreply_sender")

    text_l = (event.text or "").lower()
    kw_list = [str(k).lower() for k in (cfg.get("draft_keywords") or _DEFAULT_SENSITIVE_KEYWORDS) if str(k).strip()]
    for kw in kw_list:
        # Word-boundary for short keywords like 'pin'/'otp' so 'opinions' isn't blocked
        if len(kw) <= 4:
            if re.search(rf"\b{re.escape(kw)}\b", text_l):
                return PolicyDecision("notify_only", f"sensitive_keyword:{kw}")
        elif kw in text_l:
            return PolicyDecision("notify_only", f"sensitive_keyword:{kw}")

    allow_entry = _match_allowlist(event, cfg)
    if allow_entry is None:
        return PolicyDecision("ignore", "contact_not_allowlisted")

    persona = str(allow_entry.get("persona") or "prosun").strip().lower()
    if persona not in ("prosun", "pai", "formal"):
        persona = "prosun"

    if in_quiet_hours(cfg, now_dt=now_dt):
        return PolicyDecision("queue_morning", "quiet_hours_active", persona=persona)

    return PolicyDecision("draft", "policy_passed", persona=persona)


def is_christmas_wish(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in ("merry christmas", "happy christmas", "merry xmas", "happy xmas", "christmas wishes"))


def format_christmas_line(variant: str = "general", recipient_name: str = "") -> str:
    """Return a clean dramatic P.A.I. Christmas Protocol message from the user's pack."""
    key = (variant or "general").strip().lower()
    aliases = {
        "friends": "friend",
        "reciprocal": "reply",
        "wish_back": "reply",
    }
    key = aliases.get(key, key)
    if key not in CHRISTMAS_PROTOCOL_LINES:
        key = "general"
    msg = CHRISTMAS_PROTOCOL_LINES[key]
    clean_name = (recipient_name or "").strip()
    if clean_name and key == "friend":
        msg = f"[{clean_name}] — {msg}"
    elif clean_name and key == "family":
        msg = f"{clean_name}: {msg}"
    elif clean_name and key == "general":
        msg = f"{clean_name}, {msg[0].lower()}{msg[1:]}"
    return msg


def _fallback_draft(event: InboundMessage, persona: str) -> str:
    if is_christmas_wish(event.text):
        return format_christmas_line("reply", event.contact_name)
    name = event.contact_name or "there"
    if persona == "pai":
        return f"Transmission from {name} logged by P.A.I. Acknowledged — the creator will follow up shortly."
    if persona == "formal":
        return f"Thank you for your message, {name}. I have noted this and will follow up shortly."
    return f"Got your message, {name} — I'll get back to you shortly."


def generate_reply_draft(
    event: InboundMessage,
    persona: str = "prosun",
    thread_messages: list[str] | None = None,
) -> str:
    """Generate a reply draft respecting §6 constraints and dramatic P.A.I. seasonal rules."""
    if is_christmas_wish(event.text) and persona == "pai":
        return format_christmas_line("reply", event.contact_name)

    persona_desc = {
        "prosun": "Natural casual everyday Prosun voice — warm, concise, human.",
        "pai": "Dramatic P.A.I. assistant voice (like Jarvis — composed, sharp, polite 'This unit / the creator' flair).",
        "formal": "Polite, professional register suitable for recruiters, clients, or professors.",
    }.get(persona, "Natural concise reply.")

    history = "\n".join(f"- {m[:280]}" for m in (thread_messages or [])[-5:])
    prompt = (
        "Draft ONE short reply to this incoming message.\n"
        f"Channel: {event.channel}\n"
        f"From: {event.contact_name or event.contact_id}\n"
        f"Persona: {persona_desc}\n"
        + (f"Subject: {event.subject}\n" if event.subject else "")
        + (f"Recent thread messages:\n{history}\n" if history else "")
        + f"Latest incoming message:\n{event.text[:900]}\n\n"
        "Strict constraints:\n"
        "1. Reply ONLY to what was asked; do NOT invent facts, dates, prices, links, or commitments.\n"
        "2. If key information is missing, ask one short clarifying question instead of guessing.\n"
        "3. Match the contact's language (English, Hinglish, or Bengali as appropriate).\n"
        "4. Output ONLY the exact reply text — no quotes, no preamble, no explanations.\n"
    )

    try:
        from core import gemini
        resp = gemini.call(prompt, tier=gemini.FAST, timeout_ms=15_000)
        txt = (getattr(resp, "text", None) or "").strip() if resp is not None else ""
        if txt:
            return txt
    except Exception:
        pass

    return _fallback_draft(event, persona)


def stage_draft_for_approval(
    event: InboundMessage,
    draft_text: str,
    sender_fn: Callable[[InboundMessage, str], tuple[bool, str]],
    dedupe: DedupeStore | None = None,
    notify_fn: Callable[[str], None] | None = None,
    audit_path: Path | None = None,
) -> str:
    """Queue draft behind HUD CONFIRM SEND / EDIT / CANCEL gate (never sends automatically)."""
    flags = check_outbound_safety(draft_text)
    append_audit(
        "drafted",
        event,
        draft_text=draft_text,
        detail=",".join(flags),
        audit_path=audit_path,
    )

    def _on_cancel(reason: str) -> None:
        append_audit(reason, event, draft_text=draft_text, audit_path=audit_path)
        if dedupe is not None:
            dedupe.mark(event.channel, event.message_id, reason)
        if notify_fn:
            notify_fn(f"SYS: Auto-reply {reason} ({event.channel} → {event.contact_name or event.contact_id}).")

    def _run_after_confirm(final_text: str) -> str:
        clean_final = (final_text or draft_text).strip()
        if not clean_final:
            append_audit("cancelled_empty", event, audit_path=audit_path)
            return "Empty draft — nothing sent."
        if clean_final != draft_text:
            append_audit("edited", event, draft_text=clean_final, audit_path=audit_path)
        ok, info = sender_fn(event, clean_final)
        status = "sent" if ok else ("mismatch_aborted" if "mismatch" in info.lower() else "failed")
        append_audit(status, event, draft_text=clean_final, detail=info, audit_path=audit_path)
        if dedupe is not None:
            dedupe.mark(event.channel, event.message_id, status)
        return info

    title = f"Reply via {event.channel.title()} → {event.contact_name or event.contact_id}"
    return confirm_gate.request_draft(
        key=f"reply_{event.channel}_{event.message_id[:16]}",
        title=title,
        channel=event.channel,
        recipient=event.contact_name or event.contact_id,
        incoming_text=event.text,
        draft_text=draft_text,
        run_draft=_run_after_confirm,
        on_cancel=_on_cancel,
    )
