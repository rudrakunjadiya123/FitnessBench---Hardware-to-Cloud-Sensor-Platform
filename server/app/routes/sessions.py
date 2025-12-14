import base64
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, insert, select

from app.auth import owned_session
from app.models import (
    CollectorEvent,
    DeletedMeasurementKey,
    Device,
    IngestBatch,
    Measurement,
    Report,
    WorkoutSession,
)
from app.reservations import (
    DeviceAccessDenied,
    DeviceBusy,
    SessionIdentityConflict,
    start_session,
)
from app.routes.common import Actor, ApiError, Db, session_json
from app.schemas import SessionStart, StopRequest

router = APIRouter(prefix="/v1")
logger = logging.getLogger("uvicorn.error")


@router.post("/sessions")
def create_session(
    request: SessionStart, response: Response, db: Db, user: Actor
) -> dict:
    # Authentication may have opened a read transaction; reservation owns its transaction.
    user_id = user.id
    db.rollback()
    try:
        session, created = start_session(db, user_id, request)
    except DeviceAccessDenied as error:
        raise ApiError(
            403, "DEVICE_ACCESS_DENIED", "Device access is unavailable."
        ) from error
    except DeviceBusy as error:
        raise ApiError(
            409, "DEVICE_BUSY", "This device already has a collector."
        ) from error
    except SessionIdentityConflict as error:
        raise ApiError(
            409, "SESSION_IDENTITY_CONFLICT", "Session ID has different content."
        ) from error
    response.status_code = 201 if created else 200
    logger.info(
        "session_%s session_id=%s device_id=%s",
        "started" if created else "start_retry",
        session.id,
        session.device_id,
    )
    return session_json(session)


@router.get("/sessions")
def list_sessions(
    db: Db,
    user: Actor,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: str | None = None,
) -> dict:
    statement = select(WorkoutSession).where(
        WorkoutSession.participant_user_id == user.id,
        WorkoutSession.state != "deleted",
    )
    if cursor:
        try:
            stamp, session_id = json.loads(base64.urlsafe_b64decode(cursor + "=="))
            before = datetime.fromisoformat(stamp)
            before_id = UUID(session_id)
            if before.tzinfo is None:
                raise ValueError("Cursor needs a timezone.")
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            raise ApiError(422, "INVALID_CURSOR", "Invalid session cursor.") from error
        statement = statement.where(
            (WorkoutSession.started_at < before)
            | ((WorkoutSession.started_at == before) & (WorkoutSession.id < before_id))
        )
    rows = db.scalars(
        statement.order_by(
            WorkoutSession.started_at.desc(), WorkoutSession.id.desc()
        ).limit(limit + 1)
    ).all()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        token = json.dumps([last.started_at.isoformat(), str(last.id)]).encode()
        next_cursor = base64.urlsafe_b64encode(token).decode().rstrip("=")
    return {"items": [session_json(row) for row in page], "next_cursor": next_cursor}


@router.get("/sessions/{session_id}")
def get_session(session_id: UUID, db: Db, user: Actor) -> dict:
    session = owned_session(db, session_id, user.id)
    if session is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    return session_json(session)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: UUID, db: Db, user: Actor) -> Response:
    session = owned_session(db, session_id, user.id)
    if session is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    device_id = session.device_id
    user_id = user.id
    db.rollback()
    with db.begin():
        # Match the device-then-session lock order used by Start, Stop, and ingest.
        db.scalar(select(Device).where(Device.id == device_id).with_for_update())
        session = db.scalar(
            select(WorkoutSession)
            .where(
                WorkoutSession.id == session_id,
                WorkoutSession.participant_user_id == user_id,
            )
            .with_for_update()
        )
        if session is None or session.state == "deleted":
            raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
        db.execute(
            insert(DeletedMeasurementKey).from_select(
                ["device_run_id", "sequence"],
                select(Measurement.device_run_id, Measurement.sequence).where(
                    Measurement.session_id == session_id
                ),
            )
        )
        for model in (Report, IngestBatch, CollectorEvent, Measurement):
            db.execute(delete(model).where(model.session_id == session_id))
        session.state = "deleted"
        session.deleted_at = datetime.now(UTC)
        session.mount_snapshot_json = {}
        session.collection_ended_at = None
        session.client_collection_ended_at = None
        session.stop_received_at = None
        session.stop_reason = None
        session.upload_deadline_at = None
        session.data_revision = 0
    logger.info("session_deleted session_id=%s device_id=%s", session_id, device_id)
    return Response(status_code=204)


@router.get("/sessions/{session_id}/metrics")
def session_metrics(session_id: UUID, db: Db, user: Actor) -> dict:
    if owned_session(db, session_id, user.id) is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    statuses = dict(
        db.execute(
            select(Measurement.status, func.count())
            .where(Measurement.session_id == session_id)
            .group_by(Measurement.status)
        ).all()
    )
    keys = db.execute(
        select(Measurement.device_run_id, Measurement.sequence)
        .where(Measurement.session_id == session_id)
        .order_by(Measurement.device_run_id, Measurement.sequence)
    ).all()
    gap_sizes: list[int] = []
    previous_run = previous_sequence = None
    for run_id, sequence in keys:
        if (
            run_id == previous_run
            and previous_sequence is not None
            and sequence > previous_sequence + 1
        ):
            gap_sizes.append(sequence - previous_sequence - 1)
        previous_run, previous_sequence = run_id, sequence
    receipts = db.scalars(
        select(IngestBatch).where(IngestBatch.session_id == session_id)
    ).all()
    return {
        "sample_status_counts": {
            status: statuses.get(status, 0)
            for status in ("valid", "no_echo", "invalid_echo")
        },
        "sequence_gap_sizes": gap_sizes,
        "missing_sequence_count": sum(gap_sizes),
        "committed_batch_count": len(receipts),
        "inserted_sample_count": sum(row.inserted_samples for row in receipts),
        "deduplicated_sample_count": sum(
            row.already_present_samples for row in receipts
        ),
    }


@router.post("/sessions/{session_id}/stop")
def stop_session(session_id: UUID, request: StopRequest, db: Db, user: Actor) -> dict:
    session = owned_session(db, session_id, user.id)
    if session is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    device_id = session.device_id
    db.rollback()
    with db.begin():
        db.scalar(select(Device).where(Device.id == device_id).with_for_update())
        session = db.scalar(
            select(WorkoutSession)
            .where(WorkoutSession.id == session_id)
            .with_for_update()
        )
        if session is None or session.state == "deleted":
            raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
        if session.stop_received_at is not None:
            if (
                session.client_collection_ended_at != request.client_collection_ended_at
                or session.stop_reason != request.reason
            ):
                raise ApiError(
                    409, "STOP_CONFLICT", "Stop request has different content."
                )
        elif session.state not in {"collecting", "interrupted"}:
            raise ApiError(409, "SESSION_STATE_CONFLICT", "Session cannot be stopped.")
        else:
            now = datetime.now(UTC)
            upload_deadline = (
                session.upload_deadline_at
                if session.state == "interrupted"
                else min(now, session.collection_deadline_at) + timedelta(hours=24)
            )
            if upload_deadline is None or upload_deadline <= now:
                raise ApiError(409, "UPLOAD_CLOSED", "Session upload window is closed.")
            session.state = "uploading"
            session.collection_ended_at = now
            session.client_collection_ended_at = request.client_collection_ended_at
            session.stop_received_at = now
            session.stop_reason = request.reason
            session.upload_deadline_at = upload_deadline
    logger.info(
        "session_stopped session_id=%s device_id=%s reason=%s state=%s",
        session.id,
        session.device_id,
        session.stop_reason,
        session.state,
    )
    return session_json(session)
