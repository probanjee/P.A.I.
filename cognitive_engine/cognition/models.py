"""SQLAlchemy models for persistent cognitive episodes and working state."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CognitiveBase(DeclarativeBase):
    """Isolated declarative base so visual_engine Alembic schema migrations stay untouched."""


class CognitiveEpisode(CognitiveBase):
    __tablename__ = "cognitive_episodes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    speaker: Mapped[str] = mapped_column(String(32), nullable=False)
    user_label: Mapped[str] = mapped_column(String(128), default="local")
    security_mode: Mapped[str] = mapped_column(String(32), default="creator", index=True)
    topic: Mapped[str] = mapped_column(String(160), default="general")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    user_emotion: Mapped[str] = mapped_column(String(32), default="calm")
    assistant_emotion: Mapped[str] = mapped_column(String(32), default="calm")
    importance: Mapped[float] = mapped_column(Float, default=0.5)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class CognitiveWorkingState(CognitiveBase):
    __tablename__ = "cognitive_working_state"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_label: Mapped[str] = mapped_column(String(128), default="local")
    active_goals_json: Mapped[list] = mapped_column(JSON, default=list)
    recent_topics_json: Mapped[list] = mapped_column(JSON, default=list)
    empathy_state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    turn_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class CognitiveMemoryFact(CognitiveBase):
    __tablename__ = "cognitive_memory_facts"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    security_mode: Mapped[str] = mapped_column(String(32), default="creator", index=True)
    category: Mapped[str] = mapped_column(String(48), default="notes", index=True)
    fact_key: Mapped[str] = mapped_column(String(128), nullable=False)
    fact_value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.9)
    source: Mapped[str] = mapped_column(String(32), default="auto_turn")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class CallTranscriptRecord(CognitiveBase):
    __tablename__ = "call_transcript_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    contact_name: Mapped[str] = mapped_column(String(128), default="Boss")
    phone_number: Mapped[str] = mapped_column(String(40), default="")
    scenario: Mapped[str] = mapped_column(String(48), default="boss_checkin")
    transport: Mapped[str] = mapped_column(String(48), default="android_adb_hfp")
    status: Mapped[str] = mapped_column(String(32), default="prepared", index=True)
    initial_language: Mapped[str] = mapped_column(String(32), default="English")
    detected_language: Mapped[str] = mapped_column(String(32), default="English")
    transcript_json: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def ensure_cognitive_tables(database_url: str | None = None) -> bool:
    """Create cognitive tables idempotently when PostgreSQL is reachable."""
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        url = database_url or get_config().postgres_url
        eng = get_engine(url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
