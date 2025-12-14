"""Batch retry receipts and durable stop details.

Revision ID: 0002_ingest_and_stop
Revises: 0001_initial
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0002_ingest_and_stop"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("client_collection_ended_at", sa.DateTime(timezone=True)),
    )
    op.add_column("sessions", sa.Column("stop_received_at", sa.DateTime(timezone=True)))
    op.add_column("sessions", sa.Column("stop_reason", sa.String(32)))

    op.create_table(
        "ingest_batches",
        sa.Column(
            "session_id",
            UUID(as_uuid=True),
            sa.ForeignKey("sessions.id"),
            nullable=False,
        ),
        sa.Column("batch_id", UUID(as_uuid=True), nullable=False),
        sa.Column("body_hash", sa.String(64), nullable=False),
        sa.Column("data_revision", sa.BigInteger, nullable=False),
        sa.Column("inserted_samples", sa.Integer, nullable=False),
        sa.Column("already_present_samples", sa.Integer, nullable=False),
        sa.Column("inserted_events", sa.Integer, nullable=False),
        sa.Column("already_present_events", sa.Integer, nullable=False),
        sa.Column(
            "committed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("session_id", "batch_id"),
        sa.CheckConstraint(
            "data_revision >= 0 AND inserted_samples >= 0 AND already_present_samples >= 0 "
            "AND inserted_events >= 0 AND already_present_events >= 0",
            name="ingest_batch_counts",
        ),
    )


def downgrade() -> None:
    op.drop_table("ingest_batches")
    op.drop_column("sessions", "stop_reason")
    op.drop_column("sessions", "stop_received_at")
    op.drop_column("sessions", "client_collection_ended_at")
