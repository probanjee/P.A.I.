"""Initial visual intelligence schema (all 8 core tables + visual_nodes).

Revision ID: 20261231_0001
Revises:
Create Date: 2026-12-31 20:05:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261231_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "visual_nodes",
        sa.Column("node_id", sa.String(64), primary_key=True),
        sa.Column("hostname", sa.String(128), nullable=False),
        sa.Column("role", sa.String(32), nullable=False, server_default="secondary"),
        sa.Column("gpu_name", sa.String(128), nullable=False, server_default="unknown"),
        sa.Column("vram_total_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("vram_free_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gpu_util_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("ram_total_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ram_free_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cuda_available", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("capabilities_json", _json_type(), nullable=False),
        sa.Column("endpoint_url", sa.String(256), nullable=True),
        sa.Column("auth_fingerprint", sa.String(64), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="offline"),
        sa.Column("active_job_id", sa.String(64), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "visual_jobs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_label", sa.String(128), nullable=False, server_default="local"),
        sa.Column("security_mode", sa.String(32), nullable=False, server_default="normal"),
        sa.Column("task_type", sa.String(48), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        sa.Column("progress_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("stage", sa.String(64), nullable=False, server_default="queued"),
        sa.Column("target_node_id", sa.String(64), nullable=True),
        sa.Column("assigned_node_id", sa.String(64), nullable=True),
        sa.Column("resource_profile", sa.String(32), nullable=False, server_default="high"),
        sa.Column("zero_cost_verified", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("input_payload_json", _json_type(), nullable=False),
        sa.Column("result_summary_json", _json_type(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_visual_jobs_status", "visual_jobs", ["status"])

    op.create_table(
        "visual_job_attempts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(64), sa.ForeignKey("visual_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt_num", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("node_id", sa.String(64), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=False, server_default=""),
        sa.Column("profile_used", sa.String(32), nullable=False, server_default="high"),
        sa.Column("status", sa.String(32), nullable=False, server_default="running"),
        sa.Column("vram_peak_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ram_peak_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("oom_detected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cpu_offload_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_visual_job_attempts_job_id", "visual_job_attempts", ["job_id"])

    op.create_table(
        "visual_assets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("label", sa.String(256), nullable=False, server_default=""),
        sa.Column("storage_uri", sa.String(512), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=False, server_default="application/octet-stream"),
        sa.Column("byte_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("metadata_json", _json_type(), nullable=False),
        sa.Column("origin_node_id", sa.String(64), nullable=False, server_default="hp-omen-primary"),
        sa.Column("created_by_job_id", sa.String(64), sa.ForeignKey("visual_jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_visual_assets_kind", "visual_assets", ["kind"])
    op.create_index("ix_visual_assets_sha256", "visual_assets", ["sha256"])

    op.create_table(
        "visual_asset_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("asset_id", sa.String(64), sa.ForeignKey("visual_assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_version_id", sa.Integer(), sa.ForeignKey("visual_asset_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("version_num", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("storage_uri", sa.String(512), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("params_json", _json_type(), nullable=False),
        sa.Column("created_by_job_id", sa.String(64), sa.ForeignKey("visual_jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_visual_asset_versions_asset_id", "visual_asset_versions", ["asset_id"])

    op.create_table(
        "visual_prompts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(64), sa.ForeignKey("visual_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("raw_prompt", sa.Text(), nullable=False),
        sa.Column("enhanced_prompt", sa.Text(), nullable=True),
        sa.Column("negative_prompt", sa.Text(), nullable=True),
        sa.Column("optimizer_model", sa.String(128), nullable=True),
        sa.Column("style_intent", sa.String(64), nullable=False, server_default="natural"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_visual_prompts_job_id", "visual_prompts", ["job_id"])

    op.create_table(
        "visual_asset_relations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source_asset_id", sa.String(64), sa.ForeignKey("visual_assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_asset_id", sa.String(64), sa.ForeignKey("visual_assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation_type", sa.String(48), nullable=False),
        sa.Column("metadata_json", _json_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_visual_asset_relations_source", "visual_asset_relations", ["source_asset_id"])
    op.create_index("ix_visual_asset_relations_target", "visual_asset_relations", ["target_asset_id"])

    op.create_table(
        "visual_model_registry",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("model_id", sa.String(128), nullable=False),
        sa.Column("node_id", sa.String(64), nullable=False),
        sa.Column("role", sa.String(48), nullable=False),
        sa.Column("runtime", sa.String(48), nullable=False),
        sa.Column("vram_req_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_local_zero_cost", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(32), nullable=False, server_default="registered"),
        sa.Column("config_json", _json_type(), nullable=False),
        sa.Column("last_loaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("model_id", "node_id", name="uq_visual_model_node"),
    )

    op.create_table(
        "visual_usage",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(64), sa.ForeignKey("visual_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("node_id", sa.String(64), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=False),
        sa.Column("provider_type", sa.String(48), nullable=False),
        sa.Column("is_zero_cost", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("vram_peak_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ram_peak_mb", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_visual_usage_job_id", "visual_usage", ["job_id"])


def downgrade() -> None:
    op.drop_table("visual_usage")
    op.drop_table("visual_model_registry")
    op.drop_table("visual_asset_relations")
    op.drop_table("visual_prompts")
    op.drop_table("visual_asset_versions")
    op.drop_table("visual_assets")
    op.drop_table("visual_job_attempts")
    op.drop_table("visual_jobs")
    op.drop_table("visual_nodes")
