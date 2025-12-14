from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import HTTPException
from jwt import PyJWKClient, PyJWTError
from jwt.exceptions import PyJWKClientConnectionError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Report, User, WorkoutSession


@lru_cache(maxsize=4)
def signing_keys(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, timeout=5)


def authenticated_user(
    db: Session,
    authorization: str | None,
    settings: Settings,
    jwks_client: PyJWKClient | None = None,
) -> User:
    """Verify the token before using its subject as a database identity."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required.")
    if not all([settings.auth_issuer, settings.auth_audience, settings.auth_jwks_url]):
        raise HTTPException(status_code=503, detail="Authentication is not configured.")

    token = authorization.removeprefix("Bearer ").strip()
    try:
        keys = jwks_client or signing_keys(settings.auth_jwks_url)
        signing_key = keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=[settings.auth_algorithm],
            issuer=settings.auth_issuer,
            audience=settings.auth_audience,
            options={"require": ["exp", "iat", "sub"]},
        )
    except PyJWKClientConnectionError as error:
        raise HTTPException(
            status_code=503, detail="Authentication keys unavailable."
        ) from error
    except (PyJWTError, ValueError) as error:
        raise HTTPException(status_code=401, detail="Invalid bearer token.") from error

    subject = claims["sub"]
    if not isinstance(subject, str) or not subject:
        raise HTTPException(status_code=401, detail="Invalid bearer token.")
    user = db.scalar(select(User).where(User.auth_subject == subject))
    if user is None:
        raise HTTPException(status_code=403, detail="User is not registered.")
    return user


def owned_session(
    db: Session, session_id: UUID, user_id: UUID
) -> WorkoutSession | None:
    """Membership in a device never grants access to another person's session."""
    return db.scalar(
        select(WorkoutSession).where(
            WorkoutSession.id == session_id,
            WorkoutSession.participant_user_id == user_id,
            WorkoutSession.state != "deleted",
        )
    )


def owned_report(db: Session, report_id: UUID, user_id: UUID) -> Report | None:
    return db.scalar(
        select(Report)
        .join(WorkoutSession, Report.session_id == WorkoutSession.id)
        .where(Report.id == report_id, WorkoutSession.participant_user_id == user_id)
    )
