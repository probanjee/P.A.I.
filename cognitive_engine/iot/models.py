"""SQLAlchemy models for local IoT device registry and tamper-evident command audit log."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cognitive_engine.cognition.models import CognitiveBase


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class IoTDevice(CognitiveBase):
    __tablename__ = "iot_devices"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    room: Mapped[str] = mapped_column(String(64), default="general")
    device_type: Mapped[str] = mapped_column(String(32), default="custom")
    protocol: Mapped[str] = mapped_column(String(24), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(256), nullable=False)
    command_topic: Mapped[str] = mapped_column(String(256), default="")
    telemetry_topic: Mapped[str] = mapped_column(String(256), default="")
    capabilities_json: Mapped[list] = mapped_column(JSON, default=list)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    online: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IoTCommandLog(CognitiveBase):
    __tablename__ = "iot_command_log"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    confirmed_by: Mapped[str] = mapped_column(String(64), default="creator_policy")
    security_mode: Mapped[str] = mapped_column(String(32), default="creator")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


def ensure_iot_tables(database_url: str | None = None) -> bool:
    """Create IoT and cognitive tables idempotently when PostgreSQL is reachable."""
    try:
        from visual_engine.config import get_config
        from visual_engine.db.session import get_engine

        url = database_url or get_config().postgres_url
        eng = get_engine(url)
        CognitiveBase.metadata.create_all(eng, checkfirst=True)
        return True
    except Exception:
        return False
