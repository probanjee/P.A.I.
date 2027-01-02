"""SQLAlchemy models for Sales Records and Automated Insights under CognitiveBase."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cognitive_engine.cognition.models import CognitiveBase


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SalesRecord(CognitiveBase):
    __tablename__ = "sales_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_date: Mapped[str] = mapped_column(String(24), index=True)
    customer: Mapped[str] = mapped_column(String(128), default="Customer")
    product: Mapped[str] = mapped_column(String(160), default="Service")
    channel: Mapped[str] = mapped_column(String(48), default="direct", index=True)
    currency: Mapped[str] = mapped_column(String(12), default="USD")
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    stage: Mapped[str] = mapped_column(String(32), default="won", index=True)
    source: Mapped[str] = mapped_column(String(32), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class SalesInsight(CognitiveBase):
    __tablename__ = "sales_insights"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    period: Mapped[str] = mapped_column(String(48), default="all")
    severity: Mapped[str] = mapped_column(String(24), default="info")
    headline: Mapped[str] = mapped_column(String(240), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="")
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


def ensure_sales_tables(database_url: str | None = None) -> bool:
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        eng = get_engine(database_url or get_config().postgres_url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
