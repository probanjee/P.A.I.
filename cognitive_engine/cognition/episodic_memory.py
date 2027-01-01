"""Hybrid TF-IDF + lexical episodic memory store and persistent working context buffer."""
from __future__ import annotations

import json
import math
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from cognitive_engine.cognition.models import CognitiveEpisode, CognitiveWorkingState, ensure_cognitive_tables

_CREATOR_VISIBLE_MODES = frozenset({"creator", "creator_pending_voice", "unconfigured"})
_MAX_EPISODES = 1200
_MAX_WORKING_TURNS = 10
_MAX_GOALS = 12
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{2,}")
_GOAL_RE = re.compile(
    r"\b(?:remember to|need to|let's|we should|todo|next step|working on|goal is|plan is)\s+([^.!?\n]{6,120})",
    re.IGNORECASE,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _pai_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _infer_tags(text: str) -> list[str]:
    low = (text or "").lower()
    domain_keywords = (
        "iot", "mqtt", "sensor", "light", "robot", "blender", "triposr", "sdxl", "sam2",
        "glb", "3d", "vlm", "qwen", "memory", "security", "bug", "test", "deploy", "readme",
        "email", "whatsapp", "weather", "reminder", "project", "deadline", "health", "gpu",
    )
    tags = [kw for kw in domain_keywords if kw in low]
    return tags[:8]


def _infer_topic(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return "general"
    words = clean.split(" ")[:8]
    return " ".join(words)[:120]


class EpisodicMemoryStore:
    """Stores timestamped interaction episodes and retrieves relevant history via TF-IDF + recency."""

    def __init__(
        self,
        *,
        episodes_path: Path | None = None,
        working_path: Path | None = None,
        database_url: str | None = None,
        sync_postgres: bool = True,
    ):
        root = _pai_root()
        self.episodes_path = (episodes_path or (root / "memory" / "episodes.json")).resolve()
        self.working_path = (working_path or (root / "memory" / "working_context.json")).resolve()
        self.database_url = database_url
        self.sync_postgres = bool(sync_postgres)
        self._lock = threading.RLock()
        self._pg_ready: bool | None = None

        self._tfidf: TfidfVectorizer | None = None
        self._tfidf_matrix: Any = None
        self._cached_sig: tuple[int, str] | None = None

    def _ensure_pg(self) -> bool:
        if not self.sync_postgres:
            return False
        if self._pg_ready is not None:
            return self._pg_ready
        self._pg_ready = ensure_cognitive_tables(self.database_url)
        return self._pg_ready

    def _load_episodes_unlocked(self) -> list[dict[str, Any]]:
        if not self.episodes_path.is_file():
            return []
        try:
            data = json.loads(self.episodes_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_episodes_unlocked(self, items: list[dict[str, Any]]) -> None:
        self.episodes_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.episodes_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items[-_MAX_EPISODES:], indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.episodes_path)
        self._cached_sig = None

    def _load_working_unlocked(self) -> dict[str, Any]:
        if not self.working_path.is_file():
            return {"active_goals": [], "recent_topics": [], "recent_turns": [], "turn_count": 0}
        try:
            data = json.loads(self.working_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("active_goals", [])
                data.setdefault("recent_topics", [])
                data.setdefault("recent_turns", [])
                data.setdefault("turn_count", 0)
                return data
        except Exception:
            pass
        return {"active_goals": [], "recent_topics": [], "recent_turns": [], "turn_count": 0}

    def _save_working_unlocked(self, state: dict[str, Any]) -> None:
        self.working_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.working_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.working_path)

    def _write_pg_episode(self, ep: dict[str, Any], working: dict[str, Any]) -> None:
        if not self._ensure_pg():
            return
        try:
            from visual_engine.config import get_config
            from visual_engine.db.session import session_scope

            url = self.database_url or get_config().postgres_url
            with session_scope(url) as db:
                db.add(
                    CognitiveEpisode(
                        id=ep["id"],
                        session_id=ep.get("session_id", ""),
                        speaker=ep["speaker"],
                        user_label=ep.get("user_label", "local"),
                        security_mode=ep.get("security_mode", "creator"),
                        topic=ep.get("topic", "general")[:160],
                        text=ep["text"],
                        tags_json=list(ep.get("tags") or []),
                        user_emotion=ep.get("user_emotion", "calm"),
                        assistant_emotion=ep.get("assistant_emotion", "calm"),
                        importance=float(ep.get("importance", 0.5)),
                    )
                )
                ws = db.get(CognitiveWorkingState, "primary")
                if ws is None:
                    ws = CognitiveWorkingState(id="primary", user_label=ep.get("user_label", "local"))
                    db.add(ws)
                ws.active_goals_json = list(working.get("active_goals") or [])
                ws.recent_topics_json = list(working.get("recent_topics") or [])
                ws.turn_count = int(working.get("turn_count") or 0)
        except Exception:
            pass

    def record_episode(
        self,
        *,
        speaker: str,
        text: str,
        security_mode: str = "creator",
        user_label: str = "Creator",
        user_emotion: str = "calm",
        assistant_emotion: str = "calm",
        session_id: str = "",
        topic: str | None = None,
        tags: list[str] | None = None,
        importance: float | None = None,
    ) -> dict[str, Any] | None:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if len(clean) < 2:
            return None

        resolved_tags = list(dict.fromkeys((tags or []) + _infer_tags(clean)))
        resolved_topic = (topic or _infer_topic(clean))[:160]
        imp = float(importance) if importance is not None else min(
            1.0, 0.35 + 0.1 * len(resolved_tags) + (0.2 if speaker == "user" else 0.05)
        )
        ep = {
            "id": str(uuid.uuid4()),
            "ts": _utcnow().isoformat(),
            "session_id": session_id,
            "speaker": speaker,
            "user_label": user_label,
            "security_mode": security_mode,
            "topic": resolved_topic,
            "tags": resolved_tags,
            "text": clean[:1800],
            "user_emotion": user_emotion,
            "assistant_emotion": assistant_emotion,
            "importance": round(imp, 3),
        }

        with self._lock:
            items = self._load_episodes_unlocked()
            items.append(ep)
            self._save_episodes_unlocked(items)

            working = self._load_working_unlocked()
            turns = list(working.get("recent_turns") or [])
            turns.append({
                "ts": ep["ts"],
                "speaker": speaker,
                "security_mode": security_mode,
                "text": clean[:240],
                "emotion": user_emotion if speaker == "user" else assistant_emotion,
            })
            working["recent_turns"] = turns[-_MAX_WORKING_TURNS:]
            working["turn_count"] = int(working.get("turn_count") or 0) + 1

            topics = [t for t in (working.get("recent_topics") or []) if t != resolved_topic]
            if speaker == "user" and len(clean.split()) >= 3:
                topics.insert(0, resolved_topic)
                working["recent_topics"] = topics[:6]

            if speaker == "user" and security_mode in _CREATOR_VISIBLE_MODES:
                for m in _GOAL_RE.finditer(clean):
                    g = m.group(1).strip(" .,:;")
                    if g and g not in (working.get("active_goals") or []):
                        goals = [g] + list(working.get("active_goals") or [])
                        working["active_goals"] = goals[:_MAX_GOALS]

            self._save_working_unlocked(working)

        self._write_pg_episode(ep, working)
        return ep

    def pin_goal(self, goal: str) -> list[str]:
        g = re.sub(r"\s+", " ", (goal or "").strip())[:140]
        if not g:
            return self.get_working_state().get("active_goals", [])
        with self._lock:
            working = self._load_working_unlocked()
            goals = [x for x in (working.get("active_goals") or []) if x.lower() != g.lower()]
            goals.insert(0, g)
            working["active_goals"] = goals[:_MAX_GOALS]
            self._save_working_unlocked(working)
            return list(working["active_goals"])

    def complete_goal(self, goal_substring: str) -> list[str]:
        needle = (goal_substring or "").strip().lower()
        with self._lock:
            working = self._load_working_unlocked()
            if needle:
                working["active_goals"] = [
                    x for x in (working.get("active_goals") or []) if needle not in x.lower()
                ]
                self._save_working_unlocked(working)
            return list(working.get("active_goals") or [])

    def get_working_state(self, *, security_mode: str = "creator") -> dict[str, Any]:
        with self._lock:
            w = self._load_working_unlocked()
        can_see_private = security_mode in _CREATOR_VISIBLE_MODES
        turns = [
            t for t in (w.get("recent_turns") or [])
            if can_see_private or t.get("security_mode") == security_mode
        ]
        return {
            "active_goals": list(w.get("active_goals") or []) if can_see_private else [],
            "recent_topics": list(w.get("recent_topics") or []) if can_see_private else [],
            "recent_turns": turns[-_MAX_WORKING_TURNS:],
            "turn_count": int(w.get("turn_count") or 0),
        }

    def _rebuild_index_if_needed(self, items: list[dict[str, Any]]) -> None:
        sig = (len(items), items[-1]["id"] if items else "")
        if self._cached_sig == sig and self._tfidf_matrix is not None:
            return
        if not items:
            self._tfidf = None
            self._tfidf_matrix = None
            self._cached_sig = sig
            return
        docs = [
            f"{it.get('topic', '')} {' '.join(it.get('tags') or [])} {it.get('text', '')}"
            for it in items
        ]
        vec = TfidfVectorizer(ngram_range=(1, 2), max_features=4096)
        try:
            mat = vec.fit_transform(docs)
        except ValueError:
            self._tfidf = None
            self._tfidf_matrix = None
            self._cached_sig = sig
            return
        self._tfidf = vec
        self._tfidf_matrix = mat
        self._cached_sig = sig

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        security_mode: str = "creator",
    ) -> list[dict[str, Any]]:
        """Hybrid TF-IDF + lexical token + recency search filtered by biometric privacy tier."""
        q_clean = (query or "").strip()
        if not q_clean or security_mode == "locked":
            return []

        with self._lock:
            items = self._load_episodes_unlocked()
            if not items:
                return []
            self._rebuild_index_if_needed(items)
            tfidf = self._tfidf
            mat = self._tfidf_matrix

        can_see_private = security_mode in _CREATOR_VISIBLE_MODES
        q_tokens = set(t.lower() for t in _TOKEN_RE.findall(q_clean))

        sims = np.zeros(len(items), dtype=float)
        if tfidf is not None and mat is not None:
            try:
                qv = tfidf.transform([q_clean])
                sims = cosine_similarity(qv, mat).ravel()
            except Exception:
                pass

        now_ts = _utcnow().timestamp()
        scored: list[tuple[float, dict[str, Any]]] = []
        for idx, ep in enumerate(items):
            ep_mode = ep.get("security_mode", "creator")
            if not can_see_private and ep_mode != security_mode:
                continue

            doc_tokens = set(
                t.lower()
                for t in _TOKEN_RE.findall(f"{ep.get('topic', '')} {' '.join(ep.get('tags') or [])} {ep.get('text', '')}")
            )
            overlap = (len(q_tokens & doc_tokens) / max(1, len(q_tokens))) if q_tokens else 0.0
            cos_score = float(sims[idx]) if idx < len(sims) else 0.0
            if cos_score < 0.03 and overlap == 0.0:
                continue

            try:
                ep_dt = datetime.fromisoformat(ep["ts"])
                if ep_dt.tzinfo is None:
                    ep_dt = ep_dt.replace(tzinfo=timezone.utc)
                age_hours = max(0.0, (now_ts - ep_dt.timestamp()) / 3600.0)
            except Exception:
                age_hours = 24.0
            recency = math.exp(-age_hours / 168.0)  # gentle 7-day half-scale
            score = 0.62 * cos_score + 0.28 * overlap + 0.10 * recency
            scored.append((score, {**ep, "score": round(score, 4)}))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:max(1, limit)]]
