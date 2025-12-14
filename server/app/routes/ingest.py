import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter
from sqlalchemy import select

from app.auth import owned_session
from app.models import (
    CollectorEvent,
    DeletedMeasurementKey,
    Device,
    DeviceRun,
    IngestBatch,
    Measurement,
    WorkoutSession,
)
from app.routes.common import Actor, ApiError, Db
from app.schemas import BatchInput

router = APIRouter(prefix="/v1")
logger = logging.getLogger("uvicorn.error")


def digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def receipt_json(receipt: IngestBatch) -> dict:
    return {
        "batch_id": receipt.batch_id,
        "data_revision": receipt.data_revision,
        "inserted_samples": receipt.inserted_samples,
        "already_present_samples": receipt.already_present_samples,
        "inserted_events": receipt.inserted_events,
        "already_present_events": receipt.already_present_events,
        "committed_at": receipt.committed_at,
    }


@router.post("/sessions/{session_id}/batches")
def ingest_batch(session_id: UUID, request: BatchInput, db: Db, user: Actor) -> dict:
    session = owned_session(db, session_id, user.id)
    if session is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "Session not found.")
    device_id = session.device_id
    body_hash = digest(request.model_dump(mode="json"))
    db.rollback()
    with db.begin():
        db.scalar(select(Device).where(Device.id == device_id).with_for_update())
        session = db.scalar(
            select(WorkoutSession)
            .where(WorkoutSession.id == session_id)
            .with_for_update()
        )
        receipt = db.get(IngestBatch, (session_id, request.batch_id))
        if receipt is not None:
            if receipt.body_hash != body_hash:
                raise ApiError(
                    409, "BATCH_ID_CONFLICT", "Batch ID has different content."
                )
            logger.info(
                "batch_retry session_id=%s device_id=%s batch_id=%s",
                session_id,
                device_id,
                request.batch_id,
            )
            return receipt_json(receipt)

        now = datetime.now(UTC)
        if session.state == "collecting" and session.collection_deadline_at <= now:
            session.state = "interrupted"
            session.collection_ended_at = now
            session.upload_deadline_at = session.collection_deadline_at + timedelta(
                hours=24
            )
        if session.state not in {
            "collecting",
            "uploading",
            "interrupted",
            "finalized",
        } or (
            session.state != "collecting"
            and (
                session.upload_deadline_at is None or session.upload_deadline_at <= now
            )
        ):
            raise ApiError(409, "UPLOAD_CLOSED", "Session upload window is closed.")

        run = None
        if request.device_run is not None:
            info = request.device_run
            device = db.get(Device, device_id)
            if device.hardware_id != info.hardware_id:
                raise ApiError(
                    409, "DEVICE_MISMATCH", "Batch belongs to another device."
                )
            run = db.scalar(
                select(DeviceRun).where(
                    DeviceRun.device_id == device_id,
                    DeviceRun.boot_token == info.boot_token,
                )
            )
            if run is None:
                run = DeviceRun(
                    id=uuid4(),
                    device_id=device_id,
                    boot_token=info.boot_token,
                    firmware_version=info.firmware_version,
                    filter_version=info.filter_version,
                    protocol_version=info.protocol_version,
                )
                db.add(run)
                db.flush()
            elif (run.firmware_version, run.filter_version, run.protocol_version) != (
                info.firmware_version,
                info.filter_version,
                info.protocol_version,
            ):
                raise ApiError(409, "RUN_CONFLICT", "Run metadata has changed.")

        next_revision = session.data_revision + 1
        inserted_samples = already_samples = inserted_events = already_events = 0
        disconnect_events = 0
        for sample in request.samples:
            if db.get(DeletedMeasurementKey, (run.id, sample.sequence)) is not None:
                raise ApiError(
                    409,
                    "SAMPLE_DELETED",
                    "This sample was deleted and cannot be uploaded again.",
                )
            payload_hash = digest(sample.model_dump(mode="json"))
            existing = db.get(Measurement, (run.id, sample.sequence))
            if existing is not None:
                if (
                    existing.session_id != session_id
                    or existing.payload_hash != payload_hash
                ):
                    raise ApiError(
                        409, "SAMPLE_CONFLICT", "Sample identity has different content."
                    )
                already_samples += 1
                continue
            db.add(
                Measurement(
                    device_run_id=run.id,
                    sequence=sample.sequence,
                    device_id=device_id,
                    session_id=session_id,
                    connection_id=sample.connection_id,
                    device_uptime_ms=sample.device_uptime_ms,
                    status=sample.status,
                    raw_distance_mm=sample.raw_distance_mm,
                    filtered_distance_mm=sample.filtered_distance_mm,
                    filtered_held=sample.filtered_held,
                    phone_received_at=sample.phone_received_at,
                    phone_elapsed_ms=sample.phone_elapsed_ms,
                    ingest_revision=next_revision,
                    payload_hash=payload_hash,
                )
            )
            db.flush()
            inserted_samples += 1

        for event in request.events:
            existing = db.get(CollectorEvent, event.event_id)
            if existing is not None:
                if existing.session_id != session_id or (
                    existing.connection_id != event.connection_id
                    or existing.event_type != event.event_type
                    or existing.phone_occurred_at != event.phone_occurred_at
                    or existing.phone_elapsed_ms != event.phone_elapsed_ms
                    or existing.details_json != event.details
                ):
                    raise ApiError(
                        409, "EVENT_CONFLICT", "Event identity has different content."
                    )
                already_events += 1
                continue
            db.add(
                CollectorEvent(
                    id=event.event_id,
                    session_id=session_id,
                    connection_id=event.connection_id,
                    event_type=event.event_type,
                    phone_occurred_at=event.phone_occurred_at,
                    phone_elapsed_ms=event.phone_elapsed_ms,
                    details_json=event.details,
                    ingest_revision=next_revision,
                )
            )
            db.flush()
            inserted_events += 1
            if event.event_type == "ble_disconnected":
                disconnect_events += 1

        if inserted_samples or inserted_events:
            session.data_revision = next_revision
        receipt = IngestBatch(
            session_id=session_id,
            batch_id=request.batch_id,
            body_hash=body_hash,
            data_revision=session.data_revision,
            inserted_samples=inserted_samples,
            already_present_samples=already_samples,
            inserted_events=inserted_events,
            already_present_events=already_events,
        )
        db.add(receipt)
        db.flush()
    logger.info(
        "batch_committed session_id=%s device_id=%s batch_id=%s revision=%s samples=%s events=%s disconnects=%s",
        session_id,
        device_id,
        request.batch_id,
        receipt.data_revision,
        inserted_samples,
        inserted_events,
        disconnect_events,
    )
    return receipt_json(receipt)
