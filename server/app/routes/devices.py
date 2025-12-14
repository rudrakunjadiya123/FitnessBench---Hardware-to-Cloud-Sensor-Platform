from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import select

from app.models import Device, DeviceMembership, WorkoutSession
from app.routes.common import Actor, Db

router = APIRouter(prefix="/v1")


@router.get("/me")
def me(user: Actor) -> dict:
    return {"id": user.id}


@router.get("/devices")
def devices(db: Db, user: Actor) -> list[dict]:
    rows = db.execute(
        select(Device, WorkoutSession.id)
        .join(DeviceMembership, DeviceMembership.device_id == Device.id)
        .outerjoin(
            WorkoutSession,
            (WorkoutSession.device_id == Device.id)
            & (WorkoutSession.state == "collecting")
            & (WorkoutSession.collection_deadline_at > datetime.now(UTC)),
        )
        .where(
            DeviceMembership.user_id == user.id, DeviceMembership.revoked_at.is_(None)
        )
        .order_by(Device.display_name, Device.id)
    ).all()
    return [
        {
            "id": device.id,
            "hardware_id": device.hardware_id,
            "display_name": device.display_name,
            "available": collecting_id is None,
        }
        for device, collecting_id in rows
    ]
