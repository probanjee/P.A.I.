"""SQLAlchemy 2.x ORM models and database session management for Visual Engine."""
from __future__ import annotations

from datetime import datetime, timezone
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid.uuid4())


JsonType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


class VisualNode(Base):
    __tablename__ = "visual_nodes"

    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="secondary")
    gpu_name: Mapped[str] = mapped_column(String(128), nullable=False, default="unknown")
    vram_total_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    vram_free_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gpu_util_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ram_total_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ram_free_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cuda_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    capabilities_json: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    endpoint_url: Mapped[str | None] = mapped_column(String(256), nullable=True)
    auth_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="offline")
    active_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class VisualJob(Base):
    __tablename__ = "visual_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid_str)
    user_label: Mapped[str] = mapped_column(String(128), nullable=False, default="local")
    security_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    task_type: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    progress_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    target_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    assigned_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_profile: Mapped[str] = mapped_column(String(32), nullable=False, default="high")
    zero_cost_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    input_payload_json: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    result_summary_json: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    attempts: Mapped[list["VisualJobAttempt"]] = relationship(back_populates="job", cascade="all, delete-orphan")
    prompts: Mapped[list["VisualPrompt"]] = relationship(back_populates="job", cascade="all, delete-orphan")
    usage_records: Mapped[list["VisualUsage"]] = relationship(back_populates="job", cascade="all, delete-orphan")


class VisualJobAttempt(Base):
    __tablename__ = "visual_job_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("visual_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    profile_used: Mapped[str] = mapped_column(String(32), nullable=False, default="high")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    vram_peak_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ram_peak_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    oom_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cpu_offload_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped[VisualJob] = relationship(back_populates="attempts")


class VisualAsset(Base):
    __tablename__ = "visual_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid_str)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    storage_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False, default="application/octet-stream")
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    origin_node_id: Mapped[str] = mapped_column(String(64), nullable=False, default="hp-omen-primary")
    created_by_job_id: Mapped[str | None] = mapped_column(
        ForeignKey("visual_jobs.id", ondelete="SET NULL"), nullable=True
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    versions: Mapped[list["VisualAssetVersion"]] = relationship(
        back_populates="asset", cascade="all, delete-orphan"
    )


class VisualAssetVersion(Base):
    __tablename__ = "visual_asset_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(
        ForeignKey("visual_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("visual_asset_versions.id", ondelete="SET NULL"), nullable=True
    )
    version_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    storage_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    params_json: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    created_by_job_id: Mapped[str | None] = mapped_column(
        ForeignKey("visual_jobs.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    asset: Mapped[VisualAsset] = relationship(back_populates="versions")


class VisualPrompt(Base):
    __tablename__ = "visual_prompts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("visual_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    raw_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    enhanced_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    negative_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    optimizer_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    style_intent: Mapped[str] = mapped_column(String(64), nullable=False, default="natural")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    job: Mapped[VisualJob] = relationship(back_populates="prompts")


class VisualAssetRelation(Base):
    __tablename__ = "visual_asset_relations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_asset_id: Mapped[str] = mapped_column(
        ForeignKey("visual_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_asset_id: Mapped[str] = mapped_column(
        ForeignKey("visual_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    relation_type: Mapped[str] = mapped_column(String(48), nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class VisualModelRegistry(Base):
    __tablename__ = "visual_model_registry"
    __table_args__ = (UniqueConstraint("model_id", "node_id", name="uq_visual_model_node"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(48), nullable=False)
    runtime: Mapped[str] = mapped_column(String(48), nullable=False)
    vram_req_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_local_zero_cost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="registered")
    config_json: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    last_loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


class VisualUsage(Base):
    __tablename__ = "visual_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("visual_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(48), nullable=False)
    is_zero_cost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    vram_peak_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ram_peak_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    job: Mapped[VisualJob] = relationship(back_populates="usage_records")
