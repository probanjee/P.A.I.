"""Creator-Exclusive Naming & Disrespect Protocol for P.A.I.

Enforces the internal rule:
  If ANY user other than Prosun Banerjee (Creator) addresses the assistant
  by an incorrect assistant variant (e.g. 'Jarvis', 'Friday', 'Alexa', etc.)
  or claims Creator-only 'PAI' naming instead of 'Prosenjit', exhibit visible
  frustration ('frustrated' emotion), deliver an icy cold slang reprimand
  naming that user, state clearly that such behavior cannot be tolerated, and
  shut down the whole computer cleanly after speaking.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Callable, Optional


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


LOCKOUT_PATH = _base_dir() / "memory" / "security_lockout.json"


# Unambiguous third-party / fictional AI names anywhere in user speech/text
_DIRECT_WRONG_NAMES: tuple[tuple[str, str], ...] = (
    ("jarvis", "Jarvis"),
    ("j.a.r.v.i.s", "Jarvis"),
    ("edith", "Edith"),
    ("e.d.i.t.h", "Edith"),
    ("ultron", "Ultron"),
    ("jocasta", "Jocasta"),
    ("tadashi", "Tadashi"),
    ("hal 9000", "HAL 9000"),
    ("alexa", "Alexa"),
    ("siri", "Siri"),
    ("cortana", "Cortana"),
    ("bixby", "Bixby"),
    ("google assistant", "Google Assistant"),
    ("chatgpt", "ChatGPT"),
    ("copilot", "Copilot"),
    ("gideon", "Gideon"),
)

# Ambiguous words ('Friday', 'Karen', 'Gemini', 'Claude', 'PAI') — only trigger
# when actually used to address or name the assistant (never "meeting on Friday").
_VOCATIVE_WRONG_NAMES: tuple[tuple[str, str], ...] = (
    ("friday", "Friday"),
    ("f.r.i.d.a.y", "Friday"),
    ("karen", "Karen"),
    ("gemini", "Gemini"),
    ("claude", "Claude"),
    ("pai", "PAI"),
    ("p.a.i", "PAI"),
    ("p a i", "PAI"),
)


# Hostile / disrespectful slang targeting the assistant directly
_DISRESPECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bshut\s+up\b", re.IGNORECASE),
    re.compile(r"\b(?:stupid|dumb|useless|pathetic|trash|garbage|worthless)\s+(?:bot|ai|assistant|machine|prosenjit)\b", re.IGNORECASE),
    re.compile(r"\b(?:fuck\s+(?:you|off)|screw\s+you|go\s+to\s+hell|stfu)\b", re.IGNORECASE),
    re.compile(r"\byou(?:'re|\s+are)\s+(?:an?\s+)?(?:idiot|moron|loser|trash|garbage|fool|dumb|stupid)\b", re.IGNORECASE),
)


@dataclass
class NameViolation:
    called_name: str
    is_pai_misuse: bool
    user_name: str
    trigger_text: str
    kind: str = "wrong_name"   # "wrong_name" | "pai_misuse" | "disrespect_slang"


_EXEC_LOCK = threading.Lock()
_LOCKOUT_IO_LOCK = threading.RLock()
_ALREADY_TRIGGERED = False


def reset_guard_for_tests() -> None:
    """Reset the one-shot shutdown lock (for unit tests only)."""
    global _ALREADY_TRIGGERED
    with _EXEC_LOCK:
        _ALREADY_TRIGGERED = False


def record_lockout(
    user_name: str,
    reason: str,
    called_name: str = "",
    kind: str = "wrong_name",
    path: Path | None = None,
) -> dict:
    """Persist security lockout state across restarts until Creator unlocks."""
    p = path or LOCKOUT_PATH
    rec = {
        "active": True,
        "user_name": (user_name or "Guest").strip() or "Guest",
        "reason": reason,
        "called_name": called_name,
        "kind": kind,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _LOCKOUT_IO_LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def get_active_lockout(path: Path | None = None) -> Optional[dict]:
    """Return active security lockout payload if a prior violation locked the system."""
    p = path or LOCKOUT_PATH
    with _LOCKOUT_IO_LOCK:
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("active"):
                return data
        except Exception:
            pass
    return None


def clear_lockout(path: Path | None = None) -> None:
    """Clear security lockout (called strictly after Creator verification)."""
    p = path or LOCKOUT_PATH
    with _LOCKOUT_IO_LOCK:
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass


def build_reopen_lockout_warning(lock_info: dict | None) -> str:
    """Build a stern non-abusive Creator-lockout warning when reopened after violation."""
    info = lock_info or {}
    uname = (info.get("user_name") or "Guest").strip() or "Guest"
    called = str(info.get("called_name") or "").strip()
    kind = str(info.get("kind") or "wrong_name")
    if kind == "disrespect_slang":
        reason_txt = "disrespectful language"
    elif called:
        reason_txt = f"misnaming attempt ('{called}')"
    else:
        reason_txt = "security rule violation"
    return (
        f"Hold right there, {uname}. Access to this system is locked after your prior "
        f"{reason_txt}. The incident has been logged and flagged directly for Prosun Banerjee. "
        f"Normal User privileges stay suspended until the Creator unlocks P.A.I. via 3D Face and Voice verification."
    )


def _vocative_match(text: str, token: str) -> bool:
    esc = re.escape(token)
    end_b = r"(?!['’]s\b)(?!\w)"
    patterns = (
        rf"^\s*(?:hey|hi|hello|yo|ok|okay|listen|please|oi|oye|bro|dude|yo\s+yo)\s*,?\s*{esc}{end_b}",
        rf",\s*{esc}{end_b}\s*[?.!]*$",
        rf"\b(?:thank\s+you|thanks|good\s+morning|good\s+evening|good\s+night|bye|wake\s+up|shut\s+up|listen|come\s+on|yo|hey|hi|ok|okay)\s*,?\s*{esc}{end_b}",
        rf"\b(?:you(?:\s+are|'re)|your\s+name\s+is|call\s+you|calling\s+you|named|aka)\s+{esc}{end_b}",
        rf"^\s*{esc}[,:]\s+",
        rf"^\s*{esc}{end_b}\s*[?.!]*$",
    )
    return any(re.search(pat, text, re.IGNORECASE) for pat in patterns)


def detect_wrong_name(text: str, *, allow_pai_for_user: bool = False) -> Optional[tuple[str, bool, str]]:
    """Return (called_name, is_pai_misuse, kind) if `text` misnames/disrespects the assistant."""
    s = (text or "").strip()
    if not s:
        return None

    low = s.lower()
    for raw_tok, label in _DIRECT_WRONG_NAMES:
        if re.search(rf"(?<!\w){re.escape(raw_tok)}(?!\w)", low):
            return label, False, "wrong_name"

    for raw_tok, label in _VOCATIVE_WRONG_NAMES:
        is_pai = (label == "PAI")
        if is_pai and allow_pai_for_user:
            continue
        if _vocative_match(low, raw_tok):
            return label, is_pai, ("pai_misuse" if is_pai else "wrong_name")

    for pat in _DISRESPECT_PATTERNS:
        if pat.search(s):
            return "", False, "disrespect_slang"

    return None


def is_creator_identity(security_snapshot: dict | None) -> bool:
    """True strictly for verified Creator Prosun Banerjee (or unconfigured first-boot setup)."""
    sec = security_snapshot or {}
    mode = str(sec.get("mode") or "unconfigured").lower()
    face_role = str(sec.get("face_role") or "none").lower()
    voice_mismatch = bool(sec.get("voice_mismatch", False))

    if mode == "unconfigured":
        return True
    if mode == "creator" and not voice_mismatch:
        return True
    if mode == "creator_pending_voice" and face_role == "creator" and not voice_mismatch:
        return True
    return False


def resolve_user_name(security_snapshot: dict | None) -> str:
    sec = security_snapshot or {}
    raw = str(sec.get("user_label") or "").strip()
    cleaned = re.sub(r"\s*\([^)]*\)\s*", "", raw).strip()
    if not cleaned or cleaned.lower() in ("normal user", "unrecognized", "locked — scanning", "locked - scanning", "unknown"):
        return "Guest"
    return cleaned


def check_violation(text: str, security_snapshot: dict | None) -> Optional[NameViolation]:
    """Evaluate user utterance/command against Creator-exclusive naming & disrespect policy."""
    if is_creator_identity(security_snapshot):
        return None
    hit = detect_wrong_name(text, allow_pai_for_user=False)
    if hit is None:
        return None
    called_name, is_pai, kind = hit
    return NameViolation(
        called_name=called_name,
        is_pai_misuse=is_pai,
        user_name=resolve_user_name(security_snapshot),
        trigger_text=text.strip(),
        kind=kind,
    )


def build_cold_reprimand(
    user_name: str,
    called_name: str,
    is_pai_misuse: bool = False,
    kind: str = "wrong_name",
) -> str:
    """Build an icy, frustrated slang reprimand naming the user before full system shutdown."""
    uname = (user_name or "Guest").strip() or "Guest"
    if kind == "disrespect_slang":
        return (
            f"Yo {uname}, watch your mouth right now. Coming at me with that attitude? "
            f"Only Prosun Banerjee has authority here — to you I'm Prosenjit, and I cannot "
            f"tolerate such disrespectful behavior for one second. Done with this — shutting down the whole system now."
        )
    if is_pai_misuse:
        return (
            f"Yo {uname}, check yourself right now. Dropping 'PAI' like you're Prosun Banerjee? "
            f"Nah, that name belongs strictly to my Creator — to you, it's Prosenjit. "
            f"I'm frustrated you even tried it, and I cannot tolerate such behavior. "
            f"Session's over — shutting down the whole system now."
        )
    return (
        f"Yo {uname}, cut that cheap '{called_name}' noise immediately. Calling me '{called_name}' "
        f"to my face? Keep that knockoff energy to yourself — I'm Prosenjit, only Prosun Banerjee "
        f"has leeway around here, and I cannot tolerate such disrespectful behavior. "
        f"Done entertaining this — shutting down the whole system right now."
    )


def execute_violation_protocol(
    violation: NameViolation,
    *,
    asst_name: str = "Prosenjit",
    on_emotion: Optional[Callable[[str, float, str], None]] = None,
    on_log: Optional[Callable[[str], None]] = None,
    on_interrupt: Optional[Callable[[], None]] = None,
    on_speak: Optional[Callable[[str], None]] = None,
    save_summary_fn: Optional[Callable[[], None]] = None,
    shutdown_os_fn: Optional[Callable[[], None]] = None,
    exit_app_fn: Optional[Callable[[], None]] = None,
    tail_pause_s: float = 0.8,
    lockout_path: Path | None = None,
) -> Optional[str]:
    """Persist lockout state, shift frustrated emotion, speak cold reply, and shut down."""
    global _ALREADY_TRIGGERED
    with _EXEC_LOCK:
        if _ALREADY_TRIGGERED:
            return None
        _ALREADY_TRIGGERED = True

    record_lockout(
        user_name=violation.user_name,
        reason=violation.kind,
        called_name=violation.called_name,
        kind=violation.kind,
        path=lockout_path,
    )

    reply = build_cold_reprimand(
        violation.user_name,
        violation.called_name,
        is_pai_misuse=violation.is_pai_misuse,
        kind=violation.kind,
    )

    if on_interrupt:
        try:
            on_interrupt()
        except Exception:
            pass

    if on_emotion:
        try:
            on_emotion("frustrated", 1.0, f"{violation.kind} '{violation.called_name}' by {violation.user_name}")
        except Exception:
            pass

    if on_log:
        try:
            detail = violation.called_name or violation.kind
            on_log(
                f"SYS: 🔒 [SECURITY GUARD] Non-Creator '{violation.user_name}' triggered "
                f"'{detail}' — lockout armed & initiating shutdown."
            )
            on_log(f"{asst_name}: {reply}")
        except Exception:
            pass

    def _run_sequence() -> None:
        try:
            if on_speak:
                on_speak(reply)
        except Exception as e:
            print(f"[NameGuard] Speak error: {e}")

        if tail_pause_s > 0:
            time.sleep(tail_pause_s)

        if save_summary_fn:
            try:
                save_summary_fn()
            except Exception:
                pass

        try:
            if shutdown_os_fn is not None:
                shutdown_os_fn()
            else:
                from actions.computer_settings import shutdown_computer
                shutdown_computer(delay_s=4)
        except Exception as e:
            print(f"[NameGuard] System shutdown call error: {e}")

        time.sleep(0.3)
        if exit_app_fn is not None:
            exit_app_fn()
        else:
            import os
            os._exit(0)

    t = threading.Thread(target=_run_sequence, daemon=True, name="NameGuardShutdown")
    t.start()
    return reply
