"""Real zero-cost phone call action via Android ADB + Bluetooth HFP & Gmail shortlist alerts."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from core import confirm as confirm_gate
from core.telephony.android_hfp_bridge import (
    AndroidHFPTransport,
    preflight_hardware_check,
    sanitize_phone_number,
)
from core.telephony.call_session import _CALL_LOG_PATH, MultilingualCallEngine, build_opening_script
from core.telephony.mail_alert_watcher import scan_gmail_shortlist_alerts

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_TRANSPORT: AndroidHFPTransport | None = None


def _resolve_contact_number(contact_or_number: str) -> tuple[str, str]:
    """Return ``(display_name, sanitized_number)`` checking long_term.json contacts."""
    raw = (contact_or_number or "").strip()
    direct = sanitize_phone_number(raw)
    if direct:
        return raw, direct

    from memory.memory_manager import load_memory
    mem = load_memory()
    contacts = mem.get("contacts") or {}
    q = raw.lower()
    for key, entry in contacts.items():
        val = str(entry.get("value") if isinstance(entry, dict) else entry or "")
        if not val:
            continue
        hay = f"{key} {val}".lower()
        if q and q in hay:
            parts = [p.strip() for p in val.split("|")]
            for p in reversed(parts):
                num = sanitize_phone_number(p)
                if num:
                    return (parts[0] if len(parts) > 1 else raw), num
    return raw or "Boss", ""


def _recent_project_summary() -> str:
    from memory.memory_manager import load_memory
    mem = load_memory()
    projs = mem.get("projects") or {}
    items = []
    for k, v in list(projs.items())[:3]:
        val = str(v.get("value") if isinstance(v, dict) else v or "").strip()
        if val:
            items.append(f"{k.replace('_', ' ')}: {val}")
    return "; ".join(items)


def phone_call(
    parameters: dict,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    """Place live zero-cost multilingual calls via paired Android phone (ADB + BT HFP)."""
    global _ACTIVE_TRANSPORT
    params = parameters or {}
    action = str(params.get("action") or "preflight").strip().lower()

    if security_manager is not None:
        ok_sec, sec_msg = security_manager.is_tool_allowed("phone_call")
        if not ok_sec:
            return sec_msg

    if action == "preflight" or action == "status":
        chk = preflight_hardware_check()
        if chk["ready"]:
            return (
                f"Telephony ready | ADB devices: {len(chk['authorized_devices'])} "
                f"| HFP audio: {chk['hfp_inputs'][0]['name']} -> {chk['hfp_outputs'][0]['name']}"
            )
        steps = " ".join(chk["setup_steps"])
        return f"Telephony hardware not ready ({'; '.join(chk['missing'])}). Next: {steps}"

    if action == "save_contact":
        name = str(params.get("contact_name") or "").strip()
        num = sanitize_phone_number(str(params.get("phone_number") or ""))
        if not name or not num:
            return "Provide both contact_name and a valid phone_number (6-16 digits, optional +)."
        from core.memory_consolidator import MemoryConsolidator
        saved = MemoryConsolidator().upsert_fact(
            "contacts",
            f"phone_{name}",
            f"{name} | {num}",
            security_mode=getattr(security_manager, "mode", "creator") if security_manager else "creator",
            source="phone_directory",
            pinned=True,
        )
        return f"Saved contact {name} ({num}) in persistent directory ({saved['key']})."

    if action == "history":
        if not _CALL_LOG_PATH.exists():
            return "No recorded phone calls yet."
        try:
            rows = json.loads(_CALL_LOG_PATH.read_text(encoding="utf-8"))
            if not rows:
                return "No recorded phone calls yet."
            lines = [
                f"- [{r.get('created_at','')[:16]}] {r.get('contact_name')} ({r.get('status')}) — {r.get('summary','')[:90]}"
                for r in rows[:8]
            ]
            return "Recent calls:\n" + "\n".join(lines)
        except Exception as e:
            return f"Could not read call history: {e}"

    if action == "hangup":
        with _ACTIVE_LOCK:
            tr = _ACTIVE_TRANSPORT
            _ACTIVE_TRANSPORT = None
        if tr is not None:
            tr.hangup()
            return "Call terminated via ADB KEYCODE_ENDCALL."
        return "No active call in progress."

    if action == "check_mail_and_prepare":
        ok, alerts, msg = scan_gmail_shortlist_alerts()
        if not ok:
            return msg
        if not alerts:
            return "No new interview shortlist or offer alerts found in recent unread mail."
        top = alerts[0]
        return (
            f"Detected interview alert from {top['company_name']} for '{top['job_role']}'. "
            f"Suggested call opener: \"{top['call_script']}\""
        )

    if action == "place_call":
        target_raw = str(params.get("phone_number") or params.get("contact_name") or "boss").strip()
        disp_name, num = _resolve_contact_number(target_raw)
        if not num:
            return (
                f"No phone number saved for '{target_raw}'. Say e.g. 'Save contact {target_raw} +91...' first, "
                "or provide phone_number directly."
            )

        scenario = str(params.get("scenario") or "boss_checkin").strip().lower()
        proj_upd = str(params.get("project_update") or _recent_project_summary()).strip()
        opener = build_opening_script(
            scenario,
            contact_name=str(params.get("contact_name") or disp_name),
            assistant_label=str(params.get("assistant_label") or "PAI"),
            owner_name=str(params.get("owner_name") or "Prosun"),
            project_update=proj_upd,
            company_name=str(params.get("company_name") or ""),
            job_role=str(params.get("job_role") or ""),
            user_message=str(params.get("user_message") or params.get("message") or ""),
        )

        # Confirmation gate BEFORE real cellular dial unless pre-authorized
        if not params.get("skip_confirm"):
            decision = confirm_gate.request_draft(
                title="CONFIRM OUTBOUND PHONE CALL",
                recipient=f"{disp_name} ({num})",
                initial_text=opener,
                timeout=90.0,
            )
            if not decision.get("approved"):
                return f"[CONFIRMATION_CANCELLED] Outbound call to {disp_name} was not approved."
            opener = str(decision.get("text") or opener).strip()

        chk = preflight_hardware_check()
        if not chk["ready"]:
            return (
                f"[HARDWARE_NOT_READY] Cannot place live cellular call to {disp_name} ({num}): "
                + "; ".join(chk["missing"])
                + " | Setup: " + " ".join(chk["setup_steps"])
            )

        tr = AndroidHFPTransport()
        with _ACTIVE_LOCK:
            _ACTIVE_TRANSPORT = tr
        if player and hasattr(player, "write_log"):
            player.write_log(f"[CALL] Dialing {disp_name} ({num}) via Android ADB + HFP...")
        try:
            eng = MultilingualCallEngine(
                tr,
                on_event=(lambda r: player.write_log(f"[CALL] {r['status']} — {r['summary'][:80]}"))
                if (player and hasattr(player, "write_log")) else None,
            )
            res = eng.run_call(
                phone_number=num,
                contact_name=disp_name,
                scenario=scenario,
                opening_script=opener,
                extra_context=proj_upd,
                max_turns=int(params.get("max_turns") or 4),
            )
            return f"Call {res['status']} with {disp_name}: {res['summary']}"
        finally:
            with _ACTIVE_LOCK:
                if _ACTIVE_TRANSPORT is tr:
                    _ACTIVE_TRANSPORT = None

    return f"Unknown phone_call action: {action!r}"


TOOL = {
    "name": "phone_call",
    "version": "2.0.0",
    "security_tier": "creator",
    "description": (
        "Zero-cost real phone calls via paired Android ADB + Bluetooth HFP: "
        "preflight hardware check, save contacts, check Gmail shortlist alerts, "
        "place live multilingual calls (opens in English, adapts to callee language), hangup, history."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["preflight", "status", "place_call", "check_mail_and_prepare", "save_contact", "hangup", "history"],
                "description": "Operation to perform.",
            },
            "contact_name": {"type": "STRING", "description": "Contact label e.g. 'Boss' or callee name."},
            "phone_number": {"type": "STRING", "description": "Target mobile number (digits with optional + country code)."},
            "scenario": {
                "type": "STRING",
                "enum": ["boss_checkin", "project_update", "mail_shortlist", "third_party_relay"],
                "description": "Opening call scenario template.",
            },
            "project_update": {"type": "STRING", "description": "Short project summary if scenario is project_update."},
            "company_name": {"type": "STRING", "description": "Company name if scenario is mail_shortlist."},
            "job_role": {"type": "STRING", "description": "Job role if scenario is mail_shortlist."},
            "user_message": {"type": "STRING", "description": "Message to relay on third_party_relay calls."},
            "max_turns": {"type": "INTEGER", "description": "Maximum conversation turns (default 4)."},
        },
        "required": ["action"],
    },
    "handler": phone_call,
}
