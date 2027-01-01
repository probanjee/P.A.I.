"""SQLAlchemy models for environmental CV observations and safety-audited actuator events."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cognitive_engine.cognition.models import CognitiveBase


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PhysicalSceneObservation(CognitiveBase):
    __tablename__ = "physical_scene_observations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(48), default="camera", index=True)
    image_path: Mapped[str] = mapped_column(String(512), default="")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    mean_luma: Mapped[float] = mapped_column(Float, default=0.0)
    edge_density: Mapped[float] = mapped_column(Float, default=0.0)
    motion_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    region_count: Mapped[int] = mapped_column(Integer, default=0)
    objects_json: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class PhysicalActuatorEvent(CognitiveBase):
    __tablename__ = "physical_actuator_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actuator_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    command: Mapped[str] = mapped_column(String(48), nullable=False)
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    security_mode: Mapped[str] = mapped_column(String(32), default="creator")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


def ensure_physical_tables(database_url: str | None = None) -> bool:
    """Create physical vision & actuator tables idempotently when PostgreSQL is reachable."""
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        url = database_url or get_config().postgres_url
        eng = get_engine(url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
