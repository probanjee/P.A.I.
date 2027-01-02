"""Real zero-cost phone calls across iPhone SIP/WebSocket/Phone Link and Android ADB+HFP."""
from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from core import confirm as confirm_gate
from core.telephony.android_hfp_bridge import (
    AndroidHFPTransport,
    CallTransport,
    preflight_hardware_check,
    sanitize_phone_number,
)
from core.telephony.audio_utils import load_telephony_config, save_telephony_config
from core.telephony.call_session import _CALL_LOG_PATH, MultilingualCallEngine, build_opening_script
from core.telephony.iphone_phonelink_bridge import (
    IPhonePhoneLinkTransport,
    preflight_iphone_phonelink_check,
)
from core.telephony.mail_alert_watcher import scan_gmail_shortlist_alerts
from core.telephony.sip_transport import SipVoipTransport, normalize_sip_uri, preflight_sip_check
from core.telephony.ws_call_transport import WebSocketCallTransport, preflight_ws_call_check

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_TRANSPORT: CallTransport | None = None

_VALID_TRANSPORTS = frozenset({
    "auto",
    "sip_voip",
    "api_ws",
    "iphone_phonelink_hfp",
    "android_adb_hfp",
})


def preflight_all_transports() -> dict[str, Any]:
    """Aggregate honest hardware/API readiness across all zero-cost telephony transports."""
    sip = preflight_sip_check()
    ws = preflight_ws_call_check()
    iph = preflight_iphone_phonelink_check()
    adb = preflight_hardware_check()
    cfg = load_telephony_config()
    return {
        "default_transport": cfg.get("default_transport", "auto"),
        "sip_voip": sip,
        "api_ws": ws,
        "iphone_phonelink_hfp": iph,
        "android_adb_hfp": adb,
        "any_ready": bool(sip["ready"] or ws["ready"] or iph["ready"] or adb["ready"]),
    }


def _resolve_contact_target(contact_or_target: str) -> tuple[str, str, str]:
    """Return ``(display_name, phone_number, sip_uri)`` checking persistent contacts."""
    raw = (contact_or_target or "").strip()
    tel_cfg = load_telephony_config()
    dom = str(tel_cfg.get("sip_domain") or tel_cfg.get("sip_server") or "sip.linphone.org")

    direct_num = sanitize_phone_number(raw)
    direct_sip = normalize_sip_uri(raw, dom)
    if direct_num or direct_sip:
        return raw or "Boss", direct_num, direct_sip

    from memory.memory_manager import load_memory
    mem = load_memory()
    contacts = mem.get("contacts") or {}
    q = raw.lower()
    disp = raw or "Boss"
    found_num = ""
    found_sip = ""
    for key, entry in contacts.items():
        val = str(entry.get("value") if isinstance(entry, dict) else entry or "")
        if not val:
            continue
        hay = f"{key} {val}".lower()
        if q and q in hay:
            parts = [p.strip() for p in val.split("|")]
            if len(parts) > 1 and parts[0]:
                disp = parts[0]
            for p in reversed(parts):
                n = sanitize_phone_number(p)
                if n and not found_num:
                    found_num = n
                su = normalize_sip_uri(p, dom)
                if su and not found_sip:
                    found_sip = su
    if not found_sip and q in ("boss", "iphone", "prosun", "owner", "me", ""):
        found_sip = normalize_sip_uri(str(tel_cfg.get("sip_default_target") or ""), dom)
    return disp, found_num, found_sip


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


def _select_transport(
    requested: str,
    *,
    scenario: str,
    phone_num: str,
    sip_uri: str,
    target_raw: str,
    prefer_ws_only: bool = False,
) -> tuple[CallTransport | None, str, str]:
    """Select the best zero-cost transport + dial string cleanly and honestly."""
    cfg = load_telephony_config()
    req = (requested or cfg.get("default_transport") or "auto").strip().lower()
    if req not in _VALID_TRANSPORTS:
        req = "auto"

    owner_like = (target_raw or "").strip().lower() in ("", "boss", "iphone", "prosun", "me", "owner")
    owner_scenario = scenario in ("boss_checkin", "project_update", "mail_shortlist")

    if req == "sip_voip":
        sip_chk = preflight_sip_check()
        dest = sip_uri or sip_chk.get("sip_default_target", "")
        if not sip_chk["ready"] or not dest:
            return None, "", "SIP VoIP not ready: " + "; ".join(sip_chk["missing"])
        return SipVoipTransport(), dest, ""

    if req == "api_ws":
        dest = phone_num or sip_uri or target_raw or "Boss"
        return WebSocketCallTransport(scenario=scenario), dest, ""

    if req == "iphone_phonelink_hfp":
        iph = preflight_iphone_phonelink_check()
        if not iph["ready"]:
            return None, "", "iPhone Phone Link HFP not ready: " + "; ".join(iph["missing"])
        if not phone_num:
            return None, "", "Provide a valid phone_number (+...) for iPhone cellular dialing via Phone Link."
        return IPhonePhoneLinkTransport(), phone_num, ""

    if req == "android_adb_hfp":
        adb = preflight_hardware_check()
        if not adb["ready"]:
            return None, "", "Android ADB + HFP not ready: " + "; ".join(adb["missing"])
        if not phone_num:
            return None, "", "Provide a valid phone_number (+...) for Android cellular dialing."
        return AndroidHFPTransport(), phone_num, ""

    # AUTO selection order
    if sip_uri and not phone_num:
        sip_chk = preflight_sip_check()
        if sip_chk["ready"]:
            return SipVoipTransport(), sip_uri, ""

    # Dialing a real carrier number -> try iPhone Phone Link HFP, then Android ADB+HFP
    if phone_num and not prefer_ws_only:
        iph = preflight_iphone_phonelink_check()
        if iph["ready"]:
            return IPhonePhoneLinkTransport(), phone_num, ""
        adb = preflight_hardware_check()
        if adb["ready"]:
            return AndroidHFPTransport(), phone_num, ""

    # Owner / Boss iPhone reachability -> Free SIP Linphone CallKit, then WebSocket API
    if owner_like or owner_scenario:
        sip_chk = preflight_sip_check()
        dest_sip = sip_uri or sip_chk.get("sip_default_target", "")
        if sip_chk["ready"] and dest_sip:
            return SipVoipTransport(), dest_sip, ""
        return WebSocketCallTransport(scenario=scenario), (phone_num or target_raw or "Boss"), ""

    if phone_num:
        return None, "", (
            "No cellular carrier bridge ready for PSTN number: neither iPhone Phone Link HFP nor "
            "Android ADB+HFP is paired. Pair iPhone via Windows Phone Link + Bluetooth HFP, insert a "
            "SIM in Android, or pass transport='api_ws' / SIP address."
        )

    return None, "", (
        f"No target number or SIP address saved for '{target_raw}'. Save contact first or pass "
        "transport='api_ws' to generate a direct P.A.I. voice call link."
    )


def phone_call(
    parameters: dict,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    """Place live zero-cost multilingual calls via SIP, WebSocket API, iPhone Phone Link, or Android HFP."""
    global _ACTIVE_TRANSPORT
    params = parameters or {}
    action = str(params.get("action") or "preflight").strip().lower()

    if security_manager is not None:
        ok_sec, sec_msg = security_manager.is_tool_allowed("phone_call")
        if not ok_sec:
            return sec_msg

    if action in ("preflight", "status"):
        st = preflight_all_transports()
        sip = st["sip_voip"]
        ws = st["api_ws"]
        iph = st["iphone_phonelink_hfp"]
        adb = st["android_adb_hfp"]
        lines = [
            f"Default Transport: {st['default_transport']}",
            f"- SIP VoIP (iPhone Linphone $0): {'READY (' + sip['sip_default_target'] + ')' if sip['ready'] else 'NOT SET — ' + '; '.join(sip['missing'])}",
            f"- WebSocket API ($0 iPhone/Android): READY ({ws['base_url']} | {', '.join(ws['push_channels']) or 'direct link'})",
            f"- iPhone Phone Link HFP (eSIM PSTN): {'READY (' + iph['hfp_inputs'][0]['name'] + ')' if iph['ready'] else 'NOT PAIRED — ' + '; '.join(iph['missing'])}",
            f"- Android ADB+HFP (SIM PSTN): {'READY (' + adb['hfp_inputs'][0]['name'] + ')' if adb['ready'] else 'NOT READY — ' + '; '.join(adb['missing'])}",
        ]
        return "\n".join(lines)

    if action == "configure_transport":
        allowed_keys = (
            "default_transport",
            "sip_server",
            "sip_port",
            "sip_transport",
            "sip_domain",
            "sip_username",
            "sip_password",
            "sip_default_target",
            "sip_register",
            "ntfy_topic",
            "ntfy_server",
            "telegram_bot_token",
            "telegram_chat_id",
            "ws_public_url",
            "iphone_hfp_name",
        )
        updates: dict[str, Any] = {}
        for k in allowed_keys:
            if k in params and params[k] is not None and params[k] != "":
                val = params[k]
                if k == "default_transport":
                    val = str(val).strip().lower()
                    if val not in _VALID_TRANSPORTS:
                        return f"Invalid default_transport {val!r}. Choose from {sorted(_VALID_TRANSPORTS)}."
                if k == "sip_port":
                    val = int(val)
                updates[k] = val
        if "sip_default_target" in updates:
            dom = str(updates.get("sip_domain") or updates.get("sip_server") or load_telephony_config().get("sip_domain") or "sip.linphone.org")
            cleaned_sip = normalize_sip_uri(str(updates["sip_default_target"]), dom)
            if not cleaned_sip:
                return (
                    f"Invalid iPhone Target SIP URI: {updates['sip_default_target']!r}. "
                    "Must be a single clean address like sip:probanjee@sip.linphone.org."
                )
            updates["sip_default_target"] = cleaned_sip
        if not updates:
            return "Provide at least one telephony config field (e.g. default_transport, sip_username, sip_default_target, ntfy_topic)."
        save_telephony_config(updates)
        safe_keys = [
            f"{k}={'[SECRET]' if ('password' in k or 'token' in k) else updates[k]}"
            for k in updates
        ]
        return "Saved telephony configuration locally: " + ", ".join(safe_keys)

    if action == "save_contact":
        name = str(params.get("contact_name") or "").strip()
        raw_val = str(params.get("phone_number") or params.get("sip_uri") or "").strip()
        num = sanitize_phone_number(raw_val)
        sip_u = normalize_sip_uri(raw_val)
        saved_target = num or sip_u
        if not name or not saved_target:
            return "Provide contact_name and a valid phone_number (+...) or SIP URI (sip:user@sip.linphone.org)."
        from core.memory_consolidator import MemoryConsolidator
        saved = MemoryConsolidator().upsert_fact(
            "contacts",
            f"phone_{name}",
            f"{name} | {saved_target}",
            security_mode=getattr(security_manager, "mode", "creator") if security_manager else "creator",
            source="phone_directory",
            pinned=True,
        )
        return f"Saved contact {name} ({saved_target}) in persistent directory ({saved['key']})."

    if action == "history":
        if not _CALL_LOG_PATH.exists():
            return "No recorded phone calls yet."
        try:
            rows = json.loads(_CALL_LOG_PATH.read_text(encoding="utf-8"))
            if not rows:
                return "No recorded phone calls yet."
            lines = [
                f"- [{r.get('created_at','')[:16]}] {r.get('contact_name')} ({r.get('transport','?')}:{r.get('status')}) — {r.get('summary','')[:85]}"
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
            return f"Call terminated ({tr.name})."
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
        target_raw = str(
            params.get("sip_uri") or params.get("phone_number") or params.get("contact_name") or "boss"
        ).strip()
        disp_name, num, sip_uri = _resolve_contact_target(target_raw)
        scenario = str(params.get("scenario") or "boss_checkin").strip().lower()
        req_transport = str(params.get("transport") or "auto").strip().lower()

        tr, dial_target, err = _select_transport(
            req_transport,
            scenario=scenario,
            phone_num=num,
            sip_uri=sip_uri,
            target_raw=target_raw,
        )
        if tr is None:
            return f"[HARDWARE_NOT_READY] {err}"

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

        def _execute_confirmed_call(approved_opener: str) -> str:
            global _ACTIVE_TRANSPORT
            final_text = (approved_opener or opener).strip() or opener
            with _ACTIVE_LOCK:
                _ACTIVE_TRANSPORT = tr
            if player and hasattr(player, "write_log"):
                player.write_log(f"[CALL:{tr.name}] Dialing {disp_name} ({dial_target})...")
            try:
                eng = MultilingualCallEngine(
                    tr,
                    on_event=(lambda r: player.write_log(f"[CALL:{tr.name}] {r['status']} — {r['summary'][:80]}"))
                    if (player and hasattr(player, "write_log")) else None,
                )
                res = eng.run_call(
                    phone_number=dial_target,
                    contact_name=disp_name,
                    scenario=scenario,
                    opening_script=final_text,
                    extra_context=proj_upd,
                    max_turns=int(params.get("max_turns") or 4),
                )
                return f"Call {res['status']} via {tr.name} with {disp_name}: {res['summary']}"
            finally:
                with _ACTIVE_LOCK:
                    if _ACTIVE_TRANSPORT is tr:
                        _ACTIVE_TRANSPORT = None

        if params.get("skip_confirm"):
            return _execute_confirmed_call(opener)

        def _on_cancel_call(reason: str) -> None:
            if player and hasattr(player, "write_log"):
                player.write_log(f"[CALL:{tr.name}] Call to {disp_name} cancelled ({reason}).")

        decision = confirm_gate.request_draft(
            key=f"phone_call_{uuid.uuid4().hex[:8]}",
            title=f"CONFIRM OUTBOUND CALL ({tr.name.upper()})",
            channel="phone call",
            recipient=f"{disp_name} ({dial_target})",
            incoming_text=f"Scenario: {scenario} | Transport: {tr.name}",
            draft_text=opener,
            run_draft=_execute_confirmed_call,
            on_cancel=_on_cancel_call,
            timeout_s=90.0,
        )
        if isinstance(decision, dict):
            if not decision.get("approved"):
                return f"[CONFIRMATION_CANCELLED] Outbound call to {disp_name} was not approved."
            return _execute_confirmed_call(str(decision.get("text") or opener).strip())
        return str(decision)

    return f"Unknown phone_call action: {action!r}"


TOOL = {
    "name": "phone_call",
    "version": "2.1.0",
    "security_tier": "creator",
    "description": (
        "Zero-cost real phone calls via iPhone Free SIP VoIP (Linphone CallKit), "
        "Full-Duplex WebSocket Call API (iPhone Safari / SIM-less Android), "
        "iPhone Windows Phone Link + HFP (eSIM PSTN), or Android ADB+HFP: "
        "preflight check, configure_transport, save_contact, check_mail_and_prepare, "
        "place_call (Turn 1 English -> callee language adaptation), hangup, history."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "preflight",
                    "status",
                    "place_call",
                    "configure_transport",
                    "check_mail_and_prepare",
                    "save_contact",
                    "hangup",
                    "history",
                ],
                "description": "Operation to perform.",
            },
            "transport": {
                "type": "STRING",
                "enum": ["auto", "sip_voip", "api_ws", "iphone_phonelink_hfp", "android_adb_hfp"],
                "description": "Call transport override (default 'auto').",
            },
            "contact_name": {"type": "STRING", "description": "Contact label e.g. 'Boss' or callee name."},
            "phone_number": {"type": "STRING", "description": "Target mobile number (+...) or SIP URI."},
            "sip_uri": {"type": "STRING", "description": "Explicit SIP target e.g. sip:boss@sip.linphone.org."},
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
            "default_transport": {"type": "STRING", "description": "Saved default transport for configure_transport."},
            "sip_server": {"type": "STRING", "description": "SIP server host e.g. sip.linphone.org."},
            "sip_port": {"type": "INTEGER", "description": "SIP port (5060 UDP/TCP or 5061 TLS)."},
            "sip_transport": {"type": "STRING", "description": "udp | tcp | tls."},
            "sip_username": {"type": "STRING", "description": "SIP username."},
            "sip_password": {"type": "STRING", "description": "SIP password (stored locally in api_keys.json)."},
            "sip_default_target": {"type": "STRING", "description": "Boss iPhone SIP URI e.g. sip:boss@sip.linphone.org."},
            "ntfy_topic": {"type": "STRING", "description": "Free ntfy.sh topic for instant iPhone ring alerts."},
            "ws_public_url": {"type": "STRING", "description": "Optional Tailscale/Cloudflare HTTPS URL for external mobile calls."},
        },
        "required": ["action"],
    },
    "handler": phone_call,
}
