"""Allow deletion of workout evidence while retaining a retry tombstone.

Revision ID: 0003_workout_deletion
Revises: 0002_ingest_and_stop
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_workout_deletion"
down_revision = "0002_ingest_and_stop"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.drop_constraint("session_state", "sessions", type_="check")
    op.create_check_constraint(
        "session_state",
        "sessions",
        "state IN ('collecting', 'uploading', 'finalized', 'interrupted', 'deleted')",
    )
    op.create_check_constraint(
        "session_deleted_at",
        "sessions",
        "(state = 'deleted') = (deleted_at IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("session_deleted_at", "sessions", type_="check")
    op.drop_constraint("session_state", "sessions", type_="check")
    op.create_check_constraint(
        "session_state",
        "sessions",
        "state IN ('collecting', 'uploading', 'finalized', 'interrupted')",
    )
    op.drop_column("sessions", "deleted_at")
