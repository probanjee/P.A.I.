"""Multilingual live phone call conversation engine with English Turn 1 & language adaptation."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import uuid
from typing import Any, Callable

from core.telephony.android_hfp_bridge import CallTransport, sanitize_phone_number


def _pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


_CALL_LOG_PATH = _pai_root() / "memory" / "call_logs.json"
_LOCK = threading.RLock()


def build_opening_script(
    scenario: str,
    *,
    contact_name: str = "Boss",
    assistant_label: str = "PAI",
    owner_name: str = "Prosun",
    project_update: str = "",
    company_name: str = "",
    job_role: str = "",
    user_message: str = "",
) -> str:
    """Build mandatory Turn-1 English opener matching the requested scenario."""
    sc = (scenario or "boss_checkin").strip().lower()
    if sc == "project_update":
        upd = (project_update or "all active milestones are progressing smoothly").strip()
        return f"Hello, boss. I'm here to give you a small update about your project: {upd}"
    if sc == "mail_shortlist":
        comp = (company_name or "the hiring team").strip()
        role = (job_role or "the role you applied for").strip()
        return f"Hello, boss. I've checked your mail — {comp} shortlisted you for their interview for {role}."
    if sc == "third_party_relay":
        cname = (contact_name or "there").strip()
        msg = (user_message or "I have an update from them for you.").strip()
        return (
            f"Hello {cname}. I'm {assistant_label}, {owner_name}'s assistant. "
            f"He asked me to deliver this message: {msg}"
        )
    return "Hello, boss. Are you busy?"


class MultilingualCallEngine:
    """Runs live two-way phone conversation: Turn 1 English -> detect callee language -> adapt."""

    def __init__(
        self,
        transport: CallTransport,
        *,
        log_path: Path | None = None,
        sync_postgres: bool = True,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.transport = transport
        self._log_path = log_path or _CALL_LOG_PATH
        self._sync_pg = bool(sync_postgres)
        self._on_event = on_event or (lambda _ev: None)
        self._stop = False

    def transcribe_and_detect_language(self, wav_bytes: bytes) -> tuple[str, str]:
        """Return ``(transcript, english_language_name)`` from callee WAV bytes."""
        if not wav_bytes:
            return "", "English"
        try:
            from google.genai import types as gtypes
            from core import gemini

            res = gemini.as_json(
                [
                    gtypes.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                    (
                        "Transcribe what the speaker on this phone call said verbatim and identify "
                        "the language in English (e.g. 'English', 'Hindi', 'Bengali', 'Spanish', 'Turkish'). "
                        'Return JSON only: {"text": "...", "language": "..."}'
                    ),
                ],
                tier=gemini.FAST,
                timeout_ms=10_000,
                default=None,
            )
            if isinstance(res, dict) and str(res.get("text") or "").strip():
                lang = str(res.get("language") or "English").strip().title()
                return str(res["text"]).strip(), lang
        except Exception:
            pass
        return "", "English"

    def generate_callee_reply(
        self,
        callee_text: str,
        callee_language: str,
        *,
        scenario: str,
        opening_script: str,
        history: list[dict[str, str]],
        extra_context: str = "",
    ) -> str:
        """Respond concisely to callee strictly in ``callee_language``."""
        hist_str = "\n".join(f"{h['speaker']}: {h['text']}" for h in history[-6:])
        prompt = (
            f"You are on a live voice phone call. Your opening Turn 1 in English was:\n"
            f"\"{opening_script}\"\n\n"
            f"Conversation so far:\n{hist_str}\n"
            f"Callee just said (language={callee_language}): \"{callee_text}\"\n"
            + (f"Extra context: {extra_context}\n" if extra_context else "")
            + f"\nReply naturally, politely, and concisely (1-2 short sentences) "
            f"STRICTLY in {callee_language}. Do not mix languages."
        )
        try:
            from core import gemini
            txt = gemini.text(prompt, tier=gemini.FAST, timeout_ms=10_000, default="")
            if txt:
                return txt
        except Exception:
            pass
        return f"Got it, thank you. Have a great day!" if callee_language.lower() == "english" else f"Understood ({callee_language}), thank you."

    def _save_record(self, rec: dict[str, Any]) -> None:
        with _LOCK:
            rows: list[dict[str, Any]] = []
            if self._log_path.exists():
                try:
                    loaded = json.loads(self._log_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        rows = loaded
                except Exception:
                    rows = []
            rows = [r for r in rows if r.get("id") != rec.get("id")]
            rows.insert(0, rec)
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_path.write_text(json.dumps(rows[:50], indent=2, ensure_ascii=False), encoding="utf-8")

        if self._sync_pg:
            try:
                from cognitive_engine.cognition.models import CallTranscriptRecord, ensure_cognitive_tables
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope

                if ensure_cognitive_tables():
                    with session_scope(get_config().postgres_url) as db:
                        row = db.get(CallTranscriptRecord, rec["id"])
                        if row is None:
                            db.add(CallTranscriptRecord(
                                id=rec["id"],
                                contact_name=rec["contact_name"],
                                phone_number=rec["phone_number"],
                                scenario=rec["scenario"],
                                transport=rec["transport"],
                                status=rec["status"],
                                initial_language=rec["initial_language"],
                                detected_language=rec["detected_language"],
                                transcript_json=rec["transcript"],
                                summary=rec["summary"],
                                ended_at=datetime.now(timezone.utc) if rec["status"] in ("completed", "aborted", "failed") else None,
                            ))
                        else:
                            row.status = rec["status"]
                            row.detected_language = rec["detected_language"]
                            row.transcript_json = rec["transcript"]
                            row.summary = rec["summary"]
                            row.ended_at = datetime.now(timezone.utc)
            except Exception:
                pass

    def run_call(
        self,
        *,
        phone_number: str,
        contact_name: str = "Boss",
        scenario: str = "boss_checkin",
        opening_script: str = "",
        extra_context: str = "",
        max_turns: int = 4,
    ) -> dict[str, Any]:
        call_id = f"call_{uuid.uuid4().hex[:10]}"
        clean_num = sanitize_phone_number(phone_number) or phone_number
        opener = opening_script or build_opening_script(scenario, contact_name=contact_name)
        transcript: list[dict[str, str]] = []
        detected_lang = "English"

        rec: dict[str, Any] = {
            "id": call_id,
            "contact_name": contact_name,
            "phone_number": clean_num,
            "scenario": scenario,
            "transport": self.transport.name,
            "status": "dialing",
            "initial_language": "English",
            "detected_language": detected_lang,
            "transcript": transcript,
            "summary": opener,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self._save_record(rec)
        self._on_event(rec)

        ok_dial, msg_dial = self.transport.dial(clean_num)
        if not ok_dial:
            rec["status"] = "failed"
            rec["summary"] = msg_dial
            self._save_record(rec)
            self._on_event(rec)
            return rec
        if msg_dial:
            rec["summary"] = msg_dial
            self._on_event(rec)

        ok_ans, msg_ans = self.transport.wait_for_answer(timeout_s=25.0)
        if not ok_ans:
            self.transport.hangup()
            rec["status"] = "no_answer"
            rec["summary"] = msg_ans
            self._save_record(rec)
            self._on_event(rec)
            return rec

        rec["status"] = "active"
        # Mandatory Turn 1: Always speak in English first
        transcript.append({"speaker": "PAI", "language": "English", "text": opener})
        self._save_record(rec)
        self._on_event(rec)
        self.transport.speak(opener, language="English")

        try:
            for _ in range(max(1, int(max_turns))):
                if self._stop:
                    break
                wav_b, _sr = self.transport.listen(timeout_s=9.0)
                if not wav_b:
                    break
                heard_text, lang = self.transcribe_and_detect_language(wav_b)
                if not heard_text:
                    break
                detected_lang = lang or detected_lang
                rec["detected_language"] = detected_lang
                transcript.append({"speaker": contact_name, "language": detected_lang, "text": heard_text})
                self._on_event(rec)

                low = heard_text.lower()
                if any(w in low for w in ("bye", "goodbye", "hang up", "disconnect", "talk later")):
                    farewell = "Alright, goodbye!" if detected_lang.lower() == "english" else self.generate_callee_reply(
                        heard_text, detected_lang, scenario=scenario, opening_script=opener, history=transcript, extra_context=extra_context
                    )
                    transcript.append({"speaker": "PAI", "language": detected_lang, "text": farewell})
                    self.transport.speak(farewell, language=detected_lang)
                    break

                reply = self.generate_callee_reply(
                    heard_text,
                    detected_lang,
                    scenario=scenario,
                    opening_script=opener,
                    history=transcript,
                    extra_context=extra_context,
                )
                transcript.append({"speaker": "PAI", "language": detected_lang, "text": reply})
                self._save_record(rec)
                self._on_event(rec)
                self.transport.speak(reply, language=detected_lang)
        finally:
            self.transport.hangup()

        rec["status"] = "completed"
        rec["summary"] = f"{len(transcript)} turns | Languages: English -> {detected_lang}"
        self._save_record(rec)
        self._on_event(rec)
        return rec
