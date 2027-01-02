"""SQLAlchemy models for Social Media planning, scheduling, and analytics under CognitiveBase."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cognitive_engine.cognition.models import CognitiveBase


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SocialCampaign(CognitiveBase):
    __tablename__ = "social_campaigns"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    goal: Mapped[str] = mapped_column(Text, default="")
    platforms_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class SocialPost(CognitiveBase):
    __tablename__ = "social_posts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    platform: Mapped[str] = mapped_column(String(32), default="local", index=True)
    content_type: Mapped[str] = mapped_column(String(32), default="post")
    title: Mapped[str] = mapped_column(String(240), default="")
    caption: Mapped[str] = mapped_column(Text, nullable=False)
    hashtags_json: Mapped[list] = mapped_column(JSON, default=list)
    media_path: Mapped[str] = mapped_column(String(512), default="")
    scheduled_for: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    external_post_id: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SocialMetricRecord(CognitiveBase):
    __tablename__ = "social_metrics"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    post_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    platform: Mapped[str] = mapped_column(String(32), default="local", index=True)
    impressions: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(32), default="csv_import")
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


def ensure_social_tables(database_url: str | None = None) -> bool:
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        eng = get_engine(database_url or get_config().postgres_url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
