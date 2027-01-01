"""SQLAlchemy models for persistent cognitive episodes and working state."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Integer, JSON, String, Text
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
