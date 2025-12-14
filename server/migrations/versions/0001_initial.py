"""First shared-device schema: eight tables and their integrity rules.

Revision ID: 0001_initial
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("auth_subject", sa.String(255), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_table(
        "devices",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("hardware_id", sa.String(16), nullable=False, unique=True),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_table(
        "device_memberships",
        sa.Column(
            "device_id", UUID(as_uuid=True), sa.ForeignKey("devices.id"), nullable=False
        ),
        sa.Column(
            "user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("device_id", "user_id"),
        sa.CheckConstraint("role IN ('manager', 'member')", name="membership_role"),
        sa.CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= granted_at", name="membership_dates"
        ),
    )
    op.create_index(
        "active_memberships_by_user",
        "device_memberships",
        ["user_id", "device_id"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "sessions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "device_id", UUID(as_uuid=True), sa.ForeignKey("devices.id"), nullable=False
        ),
        sa.Column(
            "participant_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column(
            "exercise_type", sa.String(16), server_default="push_up", nullable=False
        ),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("mount_snapshot_json", JSONB, nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("collection_ended_at", sa.DateTime(timezone=True)),
        sa.Column("collection_deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("upload_deadline_at", sa.DateTime(timezone=True)),
        sa.Column("data_revision", sa.BigInteger, server_default="0", nullable=False),
        sa.UniqueConstraint("id", "device_id", name="sessions_id_device_key"),
        sa.CheckConstraint("exercise_type = 'push_up'", name="session_exercise_v1"),
        sa.CheckConstraint(
            "state IN ('collecting', 'uploading', 'finalized', 'interrupted')",
            name="session_state",
        ),
        sa.CheckConstraint("data_revision >= 0", name="session_revision"),
        sa.CheckConstraint(
            "collection_deadline_at > started_at", name="session_deadline"
        ),
    )
    op.create_index(
        "one_collecting_session_per_device",
        "sessions",
        ["device_id"],
        unique=True,
        postgresql_where=sa.text("state = 'collecting'"),
    )
    op.create_index(
        "sessions_for_participant",
        "sessions",
        ["participant_user_id", sa.text("started_at DESC"), "id"],
    )

    op.create_table(
        "device_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "device_id", UUID(as_uuid=True), sa.ForeignKey("devices.id"), nullable=False
        ),
        sa.Column("boot_token", sa.String(16), nullable=False),
        sa.Column("firmware_version", sa.String(32), nullable=False),
        sa.Column("filter_version", sa.Integer, nullable=False),
        sa.Column("protocol_version", sa.Integer, nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "device_id", "boot_token", name="device_runs_device_boot_key"
        ),
        sa.UniqueConstraint("id", "device_id", name="device_runs_id_device_key"),
        sa.CheckConstraint("protocol_version > 0", name="device_run_protocol"),
        sa.CheckConstraint("filter_version > 0", name="device_run_filter"),
    )
    op.create_table(
        "measurements",
        sa.Column("device_run_id", UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.BigInteger, nullable=False),
        sa.Column("device_id", UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", UUID(as_uuid=True), nullable=False),
        sa.Column("connection_id", UUID(as_uuid=True), nullable=False),
        sa.Column("device_uptime_ms", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("raw_distance_mm", sa.Integer),
        sa.Column("filtered_distance_mm", sa.Integer),
        sa.Column(
            "filtered_held", sa.Boolean, server_default=sa.text("false"), nullable=False
        ),
        sa.Column("phone_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("phone_elapsed_ms", sa.BigInteger, nullable=False),
        sa.Column("ingest_revision", sa.BigInteger, nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("device_run_id", "sequence"),
        sa.ForeignKeyConstraint(
            ["device_run_id", "device_id"], ["device_runs.id", "device_runs.device_id"]
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "device_id"], ["sessions.id", "sessions.device_id"]
        ),
        sa.CheckConstraint(
            "sequence BETWEEN 0 AND 4294967295", name="measurement_sequence"
        ),
        sa.CheckConstraint(
            "device_uptime_ms BETWEEN 0 AND 4294967295", name="measurement_uptime"
        ),
        sa.CheckConstraint(
            "phone_elapsed_ms >= 0 AND ingest_revision >= 0",
            name="measurement_revisions",
        ),
        sa.CheckConstraint(
            "status IN ('valid', 'no_echo', 'invalid_echo')", name="measurement_status"
        ),
        sa.CheckConstraint(
            "(status = 'valid' AND raw_distance_mm BETWEEN 1 AND 65534) OR (status <> 'valid' AND raw_distance_mm IS NULL)",
            name="measurement_raw_shape",
        ),
        sa.CheckConstraint(
            "filtered_distance_mm IS NULL OR filtered_distance_mm BETWEEN 1 AND 65534",
            name="measurement_filtered_range",
        ),
        sa.CheckConstraint(
            "(status = 'valid' AND filtered_distance_mm IS NOT NULL AND NOT filtered_held) OR (status <> 'valid' AND ((filtered_held AND filtered_distance_mm IS NOT NULL) OR (NOT filtered_held AND filtered_distance_mm IS NULL)))",
            name="measurement_filter_shape",
        ),
    )
    op.create_index(
        "measurements_for_session_time",
        "measurements",
        ["session_id", "device_run_id", "device_uptime_ms"],
    )
    op.create_index(
        "measurements_for_session_revision",
        "measurements",
        ["session_id", "ingest_revision"],
    )

    op.create_table(
        "collector_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            UUID(as_uuid=True),
            sa.ForeignKey("sessions.id"),
            nullable=False,
        ),
        sa.Column("connection_id", UUID(as_uuid=True)),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("phone_occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("phone_elapsed_ms", sa.BigInteger, nullable=False),
        sa.Column(
            "details_json", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("ingest_revision", sa.BigInteger, nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "phone_elapsed_ms >= 0 AND ingest_revision >= 0",
            name="collector_event_revisions",
        ),
    )
    op.create_index(
        "collector_events_for_session_revision",
        "collector_events",
        ["session_id", "ingest_revision"],
    )

    op.create_table(
        "reports",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            UUID(as_uuid=True),
            sa.ForeignKey("sessions.id"),
            nullable=False,
        ),
        sa.Column("input_revision", sa.BigInteger, nullable=False),
        sa.Column("algorithm_version", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("rep_count", sa.Integer),
        sa.Column("quality_metrics_json", JSONB, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "session_id",
            "input_revision",
            "algorithm_version",
            name="reports_analysis_key",
        ),
        sa.CheckConstraint("input_revision >= 0", name="report_revision"),
        sa.CheckConstraint(
            "status IN ('usable', 'limited', 'insufficient_data')", name="report_status"
        ),
        sa.CheckConstraint("rep_count IS NULL OR rep_count >= 0", name="report_count"),
        sa.CheckConstraint(
            "status <> 'insufficient_data' OR rep_count IS NULL",
            name="report_insufficient_count",
        ),
    )


def downgrade() -> None:
    op.drop_table("reports")
    op.drop_table("collector_events")
    op.drop_table("measurements")
    op.drop_table("device_runs")
    op.drop_table("sessions")
    op.drop_table("device_memberships")
    op.drop_table("devices")
    op.drop_table("users")
