"""Unified Perpetual Cognition facade combining working context, episodic TF-IDF recall & empathy."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from cognitive_engine.cognition.empathy import EmpathyState, EmpathyTracker
from cognitive_engine.cognition.episodic_memory import EpisodicMemoryStore
from core.emotion import infer_emotion_from_text

_CREATOR_VISIBLE_MODES = frozenset({"creator", "creator_pending_voice", "unconfigured"})


class PerpetualCognitionService:
    """Maintains continuous context, hybrid episodic recall, and empathy across reconnects."""

    def __init__(
        self,
        *,
        episodes_path: Path | None = None,
        working_path: Path | None = None,
        empathy_path: Path | None = None,
        database_url: str | None = None,
        sync_postgres: bool = True,
    ):
        self.episodic = EpisodicMemoryStore(
            episodes_path=episodes_path,
            working_path=working_path,
            database_url=database_url,
            sync_postgres=sync_postgres,
        )
        self.empathy = EmpathyTracker(state_path=empathy_path)
        from core.memory_consolidator import MemoryConsolidator
        isolated_dir = episodes_path.parent if episodes_path is not None else None
        self.consolidator = MemoryConsolidator(
            use_global_long_term=(isolated_dir is None),
            fallback_facts_path=(isolated_dir / "consolidated_facts.json") if isolated_dir is not None else None,
            guest_facts_path=(isolated_dir / "guest_facts.json") if isolated_dir is not None else None,
            sync_postgres=sync_postgres,
            database_url=database_url,
        )
        self._lock = threading.RLock()

    def record_turn(
        self,
        speaker: str,
        text: str,
        *,
        security_mode: str = "creator",
        user_label: str = "Creator",
        session_id: str = "",
        emotion: str | None = None,
        local_hour: int | None = None,
    ) -> dict[str, Any]:
        """Persist turn episode and update smoothed empathy state."""
        sp = (speaker or "user").strip().lower()
        inf_emo, _ = infer_emotion_from_text(text)
        emp_state: EmpathyState
        if sp == "user":
            emp_state = self.empathy.observe_user_text(text, local_hour=local_hour)
            u_emo = emotion or emp_state.last_user_tone or inf_emo
            a_emo = emp_state.recommended_emotion
        else:
            emp_state = self.empathy.snapshot()
            u_emo = emp_state.last_user_tone
            a_emo = emotion or inf_emo

        ep = self.episodic.record_episode(
            speaker=sp,
            text=text,
            security_mode=security_mode,
            user_label=user_label,
            user_emotion=u_emo,
            assistant_emotion=a_emo,
            session_id=session_id,
        )
        extracted: list[dict[str, Any]] = []
        if sp == "user":
            try:
                extracted = self.consolidator.consolidate_turn(
                    sp, text, security_mode=security_mode
                )
            except Exception:
                extracted = []
        return {
            "episode": ep,
            "empathy": emp_state.to_dict(),
            "extracted_facts": extracted,
        }

    def recall(
        self,
        query: str,
        *,
        limit: int = 8,
        security_mode: str = "creator",
        include_facts: bool = True,
    ) -> str:
        """Combine structured long_term.json facts + TF-IDF episodic memory search cleanly."""
        parts: list[str] = []
        if include_facts and security_mode in _CREATOR_VISIBLE_MODES:
            from memory.memory_manager import search_memory
            facts = search_memory(query, limit=limit)
            if facts and not facts.startswith("Nothing stored about"):
                parts.append(facts)

        ep_hits = self.episodic.search(query, limit=max(2, limit // 2), security_mode=security_mode)
        if ep_hits:
            ep_lines = ["Relevant past episodes:"]
            for h in ep_hits:
                ts_short = str(h.get("ts") or "")[:16].replace("T", " ")
                ep_lines.append(
                    f"- [{ts_short}] ({h.get('speaker')}, score={h.get('score')}): {str(h.get('text') or '')[:200]}"
                )
            parts.append("\n".join(ep_lines))

        if not parts:
            if include_facts and security_mode in _CREATOR_VISIBLE_MODES:
                return f"Nothing stored about '{query}'."
            return f"No relevant past episodes found for '{query}'."
        return "\n\n".join(parts)

    def build_prompt_context(self, *, security_mode: str = "creator") -> str:
        """Build continuity prompt block surviving disconnects/restarts without breaking privacy."""
        if security_mode in ("locked", "voice_mismatch"):
            return ""
        work = self.episodic.get_working_state(security_mode=security_mode)
        lines: list[str] = []

        goals = work.get("active_goals") or []
        if goals:
            lines.append("Active ongoing goals: " + "; ".join(goals[:5]))

        topics = work.get("recent_topics") or []
        if topics:
            lines.append("Recent continuity topics: " + " | ".join(topics[:4]))

        turns = work.get("recent_turns") or []
        if turns:
            lines.append("Latest exchange continuity:")
            for t in turns[-4:]:
                who = "User" if t.get("speaker") == "user" else "PAI"
                lines.append(f"  - {who}: {str(t.get('text') or '')[:140]}")

        guidance = self.empathy.prompt_guidance()
        if guidance:
            lines.append(guidance)

        if security_mode in _CREATOR_VISIBLE_MODES and not turns:
            try:
                from memory.memory_manager import get_session_archive
                arch = get_session_archive(limit=2)
                if arch:
                    lines.append("Previous session continuity:")
                    for s in arch:
                        lines.append(f"  - [{s.get('date','')}] {str(s.get('summary') or '')[:160]}")
            except Exception:
                pass

        if not lines:
            return ""
        return "[PERPETUAL COGNITION & EMPATHY CONTEXT]\n" + "\n".join(lines) + "\n\n"

    def status(self, *, security_mode: str = "creator") -> dict[str, Any]:
        return {
            "working_state": self.episodic.get_working_state(security_mode=security_mode),
            "empathy": self.empathy.snapshot().to_dict(),
        }


_DEFAULT_LOCK = threading.RLock()
_DEFAULT_SVC: PerpetualCognitionService | None = None


def get_cognition_service() -> PerpetualCognitionService:
    """Process-wide singleton sharing one cached TF-IDF index and empathy state."""
    global _DEFAULT_SVC
    with _DEFAULT_LOCK:
        if _DEFAULT_SVC is None:
            _DEFAULT_SVC = PerpetualCognitionService()
        return _DEFAULT_SVC
