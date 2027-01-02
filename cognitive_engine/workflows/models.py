"""SQLAlchemy model for Autonomous Workflows under CognitiveBase."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cognitive_engine.cognition.models import CognitiveBase


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AutonomousWorkflowJob(CognitiveBase):
    __tablename__ = "autonomous_workflow_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    topic: Mapped[str] = mapped_column(Text, default="")
    workflow_type: Mapped[str] = mapped_column(String(48), default="research_draft")
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    require_away: Mapped[bool] = mapped_column(Boolean, default=True)
    steps_json: Mapped[list] = mapped_column(JSON, default=list)
    draft_output: Mapped[str] = mapped_column(Text, default="")
    review_notes: Mapped[str] = mapped_column(Text, default="")
    pending_external_action_json: Mapped[dict] = mapped_column(JSON, default=dict)
    scheduled_for: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def ensure_workflow_tables(database_url: str | None = None) -> bool:
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        eng = get_engine(database_url or get_config().postgres_url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
