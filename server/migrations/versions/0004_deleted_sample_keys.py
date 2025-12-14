"""Retain minimal sample identities so a deleted reading cannot be re-uploaded.

Revision ID: 0004_deleted_sample_keys
Revises: 0003_workout_deletion
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0004_deleted_sample_keys"
down_revision = "0003_workout_deletion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deleted_measurement_keys",
        sa.Column(
            "device_run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("device_runs.id"),
            nullable=False,
        ),
        sa.Column("sequence", sa.BigInteger, nullable=False),
        sa.Column(
            "deleted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("device_run_id", "sequence"),
    )


def downgrade() -> None:
    op.drop_table("deleted_measurement_keys")
