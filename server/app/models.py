from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    auth_subject: Mapped[str] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    hardware_id: Mapped[str] = mapped_column(String(16), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DeviceMembership(Base):
    __tablename__ = "device_memberships"

    device_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("devices.id")
    )
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(16))
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        PrimaryKeyConstraint("device_id", "user_id"),
        CheckConstraint("role IN ('manager', 'member')", name="membership_role"),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= granted_at", name="membership_dates"
        ),
        Index(
            "active_memberships_by_user",
            "user_id",
            "device_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class WorkoutSession(Base):
    __tablename__ = "sessions"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    device_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("devices.id")
    )
    participant_user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id")
    )
    exercise_type: Mapped[str] = mapped_column(String(16), server_default="push_up")
    state: Mapped[str] = mapped_column(String(16))
    mount_snapshot_json: Mapped[dict] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    collection_ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    client_collection_ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    stop_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_reason: Mapped[str | None] = mapped_column(String(32))
    collection_deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    upload_deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("id", "device_id", name="sessions_id_device_key"),
        CheckConstraint("exercise_type = 'push_up'", name="session_exercise_v1"),
        CheckConstraint(
            "state IN ('collecting', 'uploading', 'finalized', 'interrupted', 'deleted')",
            name="session_state",
        ),
        CheckConstraint(
            "(state = 'deleted') = (deleted_at IS NOT NULL)",
            name="session_deleted_at",
        ),
        CheckConstraint("data_revision >= 0", name="session_revision"),
        CheckConstraint("collection_deadline_at > started_at", name="session_deadline"),
        Index(
            "one_collecting_session_per_device",
            "device_id",
            unique=True,
            postgresql_where=text("state = 'collecting'"),
        ),
        Index(
            "sessions_for_participant",
            "participant_user_id",
            text("started_at DESC"),
            "id",
        ),
    )


class DeviceRun(Base):
    __tablename__ = "device_runs"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    device_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("devices.id")
    )
    boot_token: Mapped[str] = mapped_column(String(16))
    firmware_version: Mapped[str] = mapped_column(String(32))
    filter_version: Mapped[int] = mapped_column(Integer)
    protocol_version: Mapped[int] = mapped_column(Integer)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("device_id", "boot_token", name="device_runs_device_boot_key"),
        UniqueConstraint("id", "device_id", name="device_runs_id_device_key"),
        CheckConstraint("protocol_version > 0", name="device_run_protocol"),
        CheckConstraint("filter_version > 0", name="device_run_filter"),
    )


class DeletedMeasurementKey(Base):
    __tablename__ = "deleted_measurement_keys"

    device_run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("device_runs.id"), primary_key=True
    )
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class IngestBatch(Base):
    __tablename__ = "ingest_batches"

    session_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("sessions.id")
    )
    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    body_hash: Mapped[str] = mapped_column(String(64))
    data_revision: Mapped[int] = mapped_column(BigInteger)
    inserted_samples: Mapped[int] = mapped_column(Integer)
    already_present_samples: Mapped[int] = mapped_column(Integer)
    inserted_events: Mapped[int] = mapped_column(Integer)
    already_present_events: Mapped[int] = mapped_column(Integer)
    committed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        PrimaryKeyConstraint("session_id", "batch_id"),
        CheckConstraint(
            "data_revision >= 0 AND inserted_samples >= 0 AND already_present_samples >= 0 "
            "AND inserted_events >= 0 AND already_present_events >= 0",
            name="ingest_batch_counts",
        ),
    )


class Measurement(Base):
    __tablename__ = "measurements"

    device_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    sequence: Mapped[int] = mapped_column(BigInteger)
    device_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    connection_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    device_uptime_ms: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    raw_distance_mm: Mapped[int | None] = mapped_column(Integer)
    filtered_distance_mm: Mapped[int | None] = mapped_column(Integer)
    filtered_held: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    phone_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    phone_elapsed_ms: Mapped[int] = mapped_column(BigInteger)
    ingest_revision: Mapped[int] = mapped_column(BigInteger)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    payload_hash: Mapped[str] = mapped_column(String(64))

    __table_args__ = (
        PrimaryKeyConstraint("device_run_id", "sequence"),
        ForeignKeyConstraint(
            ["device_run_id", "device_id"], ["device_runs.id", "device_runs.device_id"]
        ),
        ForeignKeyConstraint(
            ["session_id", "device_id"], ["sessions.id", "sessions.device_id"]
        ),
        CheckConstraint(
            "sequence BETWEEN 0 AND 4294967295", name="measurement_sequence"
        ),
        CheckConstraint(
            "device_uptime_ms BETWEEN 0 AND 4294967295", name="measurement_uptime"
        ),
        CheckConstraint(
            "phone_elapsed_ms >= 0 AND ingest_revision >= 0",
            name="measurement_revisions",
        ),
        CheckConstraint(
            "status IN ('valid', 'no_echo', 'invalid_echo')", name="measurement_status"
        ),
        CheckConstraint(
            "(status = 'valid' AND raw_distance_mm BETWEEN 1 AND 65534) OR (status <> 'valid' AND raw_distance_mm IS NULL)",
            name="measurement_raw_shape",
        ),
        CheckConstraint(
            "filtered_distance_mm IS NULL OR filtered_distance_mm BETWEEN 1 AND 65534",
            name="measurement_filtered_range",
        ),
        CheckConstraint(
            "(status = 'valid' AND filtered_distance_mm IS NOT NULL AND NOT filtered_held) OR (status <> 'valid' AND ((filtered_held AND filtered_distance_mm IS NOT NULL) OR (NOT filtered_held AND filtered_distance_mm IS NULL)))",
            name="measurement_filter_shape",
        ),
        Index(
            "measurements_for_session_time",
            "session_id",
            "device_run_id",
            "device_uptime_ms",
        ),
        Index("measurements_for_session_revision", "session_id", "ingest_revision"),
    )


class CollectorEvent(Base):
    __tablename__ = "collector_events"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("sessions.id")
    )
    connection_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(String(32))
    phone_occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    phone_elapsed_ms: Mapped[int] = mapped_column(BigInteger)
    details_json: Mapped[dict] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    ingest_revision: Mapped[int] = mapped_column(BigInteger)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "phone_elapsed_ms >= 0 AND ingest_revision >= 0",
            name="collector_event_revisions",
        ),
        Index("collector_events_for_session_revision", "session_id", "ingest_revision"),
    )


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("sessions.id")
    )
    input_revision: Mapped[int] = mapped_column(BigInteger)
    algorithm_version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    rep_count: Mapped[int | None] = mapped_column(Integer)
    quality_metrics_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "input_revision",
            "algorithm_version",
            name="reports_analysis_key",
        ),
        CheckConstraint("input_revision >= 0", name="report_revision"),
        CheckConstraint(
            "status IN ('usable', 'limited', 'insufficient_data')", name="report_status"
        ),
        CheckConstraint("rep_count IS NULL OR rep_count >= 0", name="report_count"),
        CheckConstraint(
            "status <> 'insufficient_data' OR rep_count IS NULL",
            name="report_insufficient_count",
        ),
    )
