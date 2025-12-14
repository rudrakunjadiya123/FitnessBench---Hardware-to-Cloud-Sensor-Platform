import base64
import binascii
import json
import logging
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.auth import owned_session
from app.models import CollectorEvent, Measurement, Report, WorkoutSession
from app.pushups import ALGORITHM_VERSION, SampleEvidence, analyze
from app.routes.common import Actor, ApiError, Db

router = APIRouter(prefix="/v1")
logger = logging.getLogger("uvicorn.error")


class FinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_queue_drained: bool


def report_json(report: Report) -> dict:
    return {
        "report_id": report.id,
        "session_id": report.session_id,
        "input_revision": report.input_revision,
        "algorithm_version": report.algorithm_version,
        "status": report.status,
        "rep_count": report.rep_count,
        "quality_metrics": report.quality_metrics_json,
        "created_at": report.created_at,
    }


@router.post("/sessions/{session_id}/finalize")
def finalize(session_id: UUID, request: FinalizeRequest, db: Db, user: Actor) -> dict:
    if not request.client_queue_drained:
        raise ApiError(
            409, "QUEUE_NOT_DRAINED", "Upload pending evidence before finalizing."
        )
    if owned_session(db, session_id, user.id) is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    user_id = user.id
    db.rollback()
    with db.begin():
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
        if session.state not in {"uploading", "interrupted", "finalized"}:
            raise ApiError(
                409, "SESSION_STILL_COLLECTING", "Stop collection before finalizing."
            )
        revision = session.data_revision
        existing = db.scalar(
            select(Report).where(
                Report.session_id == session_id,
                Report.input_revision == revision,
                Report.algorithm_version == ALGORITHM_VERSION,
            )
        )
        if existing is not None:
            return report_json(existing)

        measurements = db.scalars(
            select(Measurement).where(
                Measurement.session_id == session_id,
                Measurement.ingest_revision <= revision,
            )
        ).all()
        events = db.scalars(
            select(CollectorEvent).where(
                CollectorEvent.session_id == session_id,
                CollectorEvent.ingest_revision <= revision,
            )
        ).all()
        evidence = [
            SampleEvidence(
                run_id=str(row.device_run_id),
                sequence=row.sequence,
                status=row.status,
                raw_distance_mm=row.raw_distance_mm,
                filtered_distance_mm=row.filtered_distance_mm,
                filtered_held=row.filtered_held,
            )
            for row in measurements
        ]
        result = analyze(
            evidence, [row.event_type for row in events], session.mount_snapshot_json
        )
        report = Report(
            id=uuid4(),
            session_id=session_id,
            input_revision=revision,
            algorithm_version=ALGORITHM_VERSION,
            status=result.status,
            rep_count=result.rep_count,
            quality_metrics_json=result.metrics,
        )
        db.add(report)
        session.state = "finalized"
        db.flush()
    logger.info(
        "report_finalized session_id=%s device_id=%s report_id=%s revision=%s algorithm=%s status=%s",
        session.id,
        session.device_id,
        report.id,
        report.input_revision,
        report.algorithm_version,
        report.status,
    )
    return report_json(report)


@router.get("/sessions/{session_id}/report")
def latest_report(session_id: UUID, db: Db, user: Actor) -> dict:
    session = owned_session(db, session_id, user.id)
    if session is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    report = db.scalar(
        select(Report)
        .where(Report.session_id == session_id)
        .order_by(
            Report.input_revision.desc(),
            Report.created_at.desc(),
            Report.id.desc(),
        )
        .limit(1)
    )
    return {
        "status": report.status if report else "pending",
        "report": report_json(report) if report else None,
        "current_input_revision": session.data_revision,
        "report_stale": report is not None
        and report.input_revision < session.data_revision,
    }


@router.get("/sessions/{session_id}/reports")
def report_history(
    session_id: UUID,
    db: Db,
    user: Actor,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: str | None = None,
) -> dict:
    if owned_session(db, session_id, user.id) is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    statement = select(Report).where(Report.session_id == session_id)
    if cursor:
        try:
            revision, report_id = json.loads(base64.urlsafe_b64decode(cursor + "=="))
            before_id = UUID(report_id)
            if not isinstance(revision, int) or revision < 0:
                raise ValueError("Invalid revision.")
        except (ValueError, TypeError, binascii.Error) as error:
            raise ApiError(422, "INVALID_CURSOR", "Invalid report cursor.") from error
        statement = statement.where(
            (Report.input_revision < revision)
            | ((Report.input_revision == revision) & (Report.id < before_id))
        )
    rows = db.scalars(
        statement.order_by(Report.input_revision.desc(), Report.id.desc()).limit(
            limit + 1
        )
    ).all()
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = (
            base64.urlsafe_b64encode(
                json.dumps([last.input_revision, str(last.id)]).encode()
            )
            .decode()
            .rstrip("=")
        )
    return {
        "items": [report_json(row) for row in rows[:limit]],
        "next_cursor": next_cursor,
    }


def measurement_json(row: Measurement) -> dict:
    return {
        "device_run_id": row.device_run_id,
        "sequence": row.sequence,
        "device_uptime_ms": row.device_uptime_ms,
        "status": row.status,
        "raw_distance_mm": row.raw_distance_mm,
        "filtered_distance_mm": row.filtered_distance_mm,
        "filtered_held": row.filtered_held,
        "phone_received_at": row.phone_received_at,
        "ingest_revision": row.ingest_revision,
    }


@router.get("/sessions/{session_id}/measurements")
def measurements(
    session_id: UUID,
    db: Db,
    user: Actor,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    cursor: str | None = None,
    through_revision: Annotated[int | None, Query(ge=0)] = None,
) -> dict:
    if owned_session(db, session_id, user.id) is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    statement = select(Measurement).where(Measurement.session_id == session_id)
    if through_revision is not None:
        statement = statement.where(Measurement.ingest_revision <= through_revision)
    if cursor:
        try:
            stamp, run_id, sequence = json.loads(
                base64.urlsafe_b64decode(cursor + "==")
            )
            received_at = datetime.fromisoformat(stamp)
            run_uuid = UUID(run_id)
            if (
                received_at.tzinfo is None
                or not isinstance(sequence, int)
                or sequence < 0
            ):
                raise ValueError("Invalid cursor fields.")
        except (ValueError, TypeError, binascii.Error) as error:
            raise ApiError(
                422, "INVALID_CURSOR", "Invalid measurement cursor."
            ) from error
        statement = statement.where(
            (Measurement.phone_received_at > received_at)
            | (
                (Measurement.phone_received_at == received_at)
                & (Measurement.device_run_id > run_uuid)
            )
            | (
                (Measurement.phone_received_at == received_at)
                & (Measurement.device_run_id == run_uuid)
                & (Measurement.sequence > sequence)
            )
        )
    rows = db.scalars(
        statement.order_by(
            Measurement.phone_received_at,
            Measurement.device_run_id,
            Measurement.sequence,
        ).limit(limit + 1)
    ).all()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        token = json.dumps(
            [last.phone_received_at.isoformat(), str(last.device_run_id), last.sequence]
        ).encode()
        next_cursor = base64.urlsafe_b64encode(token).decode().rstrip("=")
    return {
        "items": [measurement_json(row) for row in page],
        "next_cursor": next_cursor,
    }
