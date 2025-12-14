from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Device, DeviceMembership, WorkoutSession
from app.schemas import SessionStart


class DeviceBusy(Exception):
    pass


class DeviceAccessDenied(Exception):
    pass


class SessionIdentityConflict(Exception):
    pass


def start_session(
    db: Session, user_id: UUID, request: SessionStart
) -> tuple[WorkoutSession, bool]:
    """Reserve the device in one transaction. The bool is true for a new session."""
    now = datetime.now(UTC)
    mount = request.mount.model_dump()

    with db.begin():
        # All Start requests for one device take this same row lock before checking availability.
        device = db.scalar(
            select(Device).where(Device.id == request.device_id).with_for_update()
        )
        if device is None:
            raise DeviceAccessDenied()

        existing = db.get(WorkoutSession, request.id)
        if existing is not None:
            if (
                existing.state == "deleted"
                or existing.participant_user_id != user_id
                or existing.device_id != request.device_id
                or existing.mount_snapshot_json != mount
            ):
                raise SessionIdentityConflict()
            return existing, False

        membership = db.get(DeviceMembership, (request.device_id, user_id))
        if membership is None or membership.revoked_at is not None:
            raise DeviceAccessDenied()

        active = db.scalar(
            select(WorkoutSession).where(
                WorkoutSession.device_id == request.device_id,
                WorkoutSession.state == "collecting",
            )
        )
        if active is not None:
            if active.collection_deadline_at > now:
                raise DeviceBusy()
            active.state = "interrupted"
            active.collection_ended_at = now
            active.upload_deadline_at = active.collection_deadline_at + timedelta(
                hours=24
            )

        session = WorkoutSession(
            id=request.id,
            device_id=request.device_id,
            participant_user_id=user_id,
            exercise_type="push_up",
            state="collecting",
            mount_snapshot_json=mount,
            collection_deadline_at=now + timedelta(minutes=30),
        )
        db.add(session)
        db.flush()

    return session, True
