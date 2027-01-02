"""Read-only Gmail interview shortlist and urgent project alert extraction for phone triggers."""
from __future__ import annotations

import re
from typing import Any

_SHORTLIST_RE = re.compile(
    r"\b(shortlist(?:ed)?|interview|assessment|selected|offer\s+letter|next\s+round|technical\s+round)\b",
    re.I,
)
_COMPANY_FROM_SUBJ_RE = re.compile(
    r"(?:from|at|with|by)\s+([A-Z][A-Za-z0-9&.\- ]{1,36}?)(?:\s*[-|:!,]|$)",
)
_ROLE_RE = re.compile(
    r"\bshortlisted\s+(?:you\s+)?for\s+(?:the\s+|an?\s+)?(?:(?:role|position)\s+of\s+)?([A-Za-z0-9][A-Za-z0-9 /+\-&]{2,52}?)(?:\s+(?:role|position|at|with|interview|on)|[.,;\n]|$)"
    r"|\b(?:the\s+)?(?:role|position)\s+of\s+([A-Za-z0-9][A-Za-z0-9 /+\-&]{2,52}?)(?:\s+(?:at|with|in|interview|on)|[.,;\n]|$)",
    re.I,
)


def extract_interview_alert(sender: str, subject: str, body: str) -> dict[str, Any] | None:
    """Parse structured company/role info from an interview or shortlist email."""
    combined = f"{subject}\n{body}"
    if not _SHORTLIST_RE.search(combined):
        return None

    company = ""
    if "@" in (sender or ""):
        dom = sender.split("@", 1)[1].split(">", 1)[0].strip().lower()
        root = dom.split(".")[0]
        if root and root not in ("gmail", "yahoo", "outlook", "icloud", "proton"):
            company = root.title()
    if not company:
        m_c = _COMPANY_FROM_SUBJ_RE.search(subject or "")
        if m_c:
            company = m_c.group(1).strip()
    if not company:
        company = (sender or "the company").split("<", 1)[0].strip() or "the company"

    role = ""
    m_r = _ROLE_RE.search(combined)
    if m_r:
        role = (m_r.group(1) or m_r.group(2) or "").strip(" .,:;-")
    role = role or "the shortlisted role"

    spoken = (
        f"Hello, boss. I've checked your mail — {company} shortlisted you for "
        f"their interview for {role}."
    )
    return {
        "company_name": company,
        "job_role": role,
        "sender": sender,
        "subject": subject,
        "call_script": spoken,
    }


def scan_gmail_shortlist_alerts(max_results: int = 8) -> tuple[bool, list[dict[str, Any]], str]:
    """Scan unread inbox messages for interview/shortlist triggers cleanly."""
    try:
        from email.utils import parseaddr
        from core import gmail_channel as gc

        service = gc.get_gmail_service(interactive_auth=False)
        res = service.users().messages().list(
            userId="me",
            q="is:unread in:inbox newer_than:7d",
            maxResults=max(1, int(max_results)),
        ).execute()
        alerts: list[dict[str, Any]] = []
        for item in (res.get("messages") or []):
            mid = str(item.get("id") or "")
            if not mid:
                continue
            full = service.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = full.get("payload") or {}
            hdrs = gc._headers_map(payload.get("headers") or [])
            sender = hdrs.get("from", "")
            subject = hdrs.get("subject", "")
            body = gc._extract_plain_body(payload) or str(full.get("snippet") or "")
            parsed = extract_interview_alert(sender, subject, body)
            if parsed:
                parsed["message_id"] = mid
                parsed["from_email"] = parseaddr(sender)[1]
                alerts.append(parsed)
        return True, alerts, f"Found {len(alerts)} shortlist/interview alert(s)."
    except Exception as e:
        return False, [], f"Gmail scan unavailable: {e}"
