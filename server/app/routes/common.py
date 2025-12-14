from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.auth import authenticated_user
from app.database import get_db
from app.models import User, WorkoutSession

Db = Annotated[Session, Depends(get_db)]


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message


def current_user(
    request: Request, db: Db, authorization: Annotated[str | None, Header()] = None
) -> User:
    return authenticated_user(db, authorization, request.app.state.settings)


Actor = Annotated[User, Depends(current_user)]


def session_json(session: WorkoutSession) -> dict:
    return {
        "id": session.id,
        "device_id": session.device_id,
        "state": session.state,
        "started_at": session.started_at,
        "collection_deadline_at": session.collection_deadline_at,
        "collection_ended_at": session.collection_ended_at,
        "upload_deadline_at": session.upload_deadline_at,
        "data_revision": session.data_revision,
        "mount": session.mount_snapshot_json,
    }
