"""SQLAlchemy models for tactical telemetry baselines and synthesized briefings."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cognitive_engine.cognition.models import CognitiveBase


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TacticalTelemetrySample(CognitiveBase):
    __tablename__ = "tactical_telemetry_samples"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(48), default="host", index=True)
    cpu_percent: Mapped[float] = mapped_column(Float, default=0.0)
    ram_percent: Mapped[float] = mapped_column(Float, default=0.0)
    gpu_percent: Mapped[float] = mapped_column(Float, default=0.0)
    vram_used_mb: Mapped[float] = mapped_column(Float, default=0.0)
    cpu_temp_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    iot_offline_count: Mapped[int] = mapped_column(Integer, default=0)
    anomaly_score: Mapped[float] = mapped_column(Float, default=0.0)
    is_anomaly: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class TacticalBriefing(CognitiveBase):
    __tablename__ = "tactical_briefings"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    security_mode: Mapped[str] = mapped_column(String(32), default="creator", index=True)
    status: Mapped[str] = mapped_column(String(32), default="nominal")
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    recommendations_json: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


def ensure_tactical_tables(database_url: str | None = None) -> bool:
    """Create tactical tables idempotently when PostgreSQL is reachable."""
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        url = database_url or get_config().postgres_url
        eng = get_engine(url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
