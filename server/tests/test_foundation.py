import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from jwt.exceptions import PyJWKClientConnectionError
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.auth import authenticated_user, owned_report, owned_session
from app.config import Settings
from app.database import make_engine, make_session_factory
from app.main import create_app
from app.models import (
    Device,
    DeviceMembership,
    DeviceRun,
    Measurement,
    Report,
    User,
    WorkoutSession,
)
from app.reservations import (
    DeviceAccessDenied,
    DeviceBusy,
    SessionIdentityConflict,
    start_session,
)
from app.schemas import MountSnapshot, SessionStart


@pytest.fixture(scope="module")
def factory():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set TEST_DATABASE_URL to an isolated migrated PostgreSQL test database."
        )
    if not make_url(url).database.endswith("_test"):
        pytest.fail("Integration tests require a database name ending in _test.")

    engine = make_engine(url)
    yield make_session_factory(engine)
    engine.dispose()


def seed_device(factory):
    first_user, second_user, device_id = uuid4(), uuid4(), uuid4()
    with factory.begin() as db:
        db.add_all(
            [
                User(id=first_user, auth_subject=f"test:{first_user}"),
                User(id=second_user, auth_subject=f"test:{second_user}"),
                Device(
                    id=device_id, hardware_id=uuid4().hex[:16], display_name="Test Nano"
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                DeviceMembership(
                    device_id=device_id, user_id=first_user, role="manager"
                ),
                DeviceMembership(
                    device_id=device_id, user_id=second_user, role="member"
                ),
            ]
        )
    return first_user, second_user, device_id


def request_for(device_id):
    return SessionStart(
        id=uuid4(),
        device_id=device_id,
        mount=MountSnapshot(
            position="floor", target="chest", distance_direction="decreases_on_descent"
        ),
    )


def test_migration_has_ingest_receipts_and_reservation_index(factory):
    inspector = inspect(factory.kw["bind"])
    tables = set(inspector.get_table_names()) - {"alembic_version"}
    assert tables == {
        "users",
        "devices",
        "device_memberships",
        "sessions",
        "device_runs",
        "measurements",
        "collector_events",
        "reports",
        "ingest_batches",
        "deleted_measurement_keys",
    }
    indexes = {item["name"]: item for item in inspector.get_indexes("sessions")}
    assert indexes["one_collecting_session_per_device"]["unique"]


def test_shared_membership_does_not_grant_session_or_report_access(factory):
    first_user, second_user, device_id = seed_device(factory)
    request = request_for(device_id)

    with factory() as db:
        session, created = start_session(db, first_user, request)
    assert created
    assert session.participant_user_id == first_user

    with factory() as db:
        retry, created = start_session(db, first_user, request)
    assert not created
    assert retry.id == session.id

    with factory() as db:
        assert owned_session(db, session.id, first_user) is not None
        assert owned_session(db, session.id, second_user) is None

    report_id = uuid4()
    with factory.begin() as db:
        db.add(
            Report(
                id=report_id,
                session_id=session.id,
                input_revision=0,
                algorithm_version="test-only",
                status="insufficient_data",
                rep_count=None,
                quality_metrics_json={},
            )
        )
    with factory() as db:
        assert owned_report(db, report_id, first_user) is not None
        assert owned_report(db, report_id, second_user) is None

    with factory() as db, pytest.raises(DeviceBusy):
        start_session(db, second_user, request_for(device_id))

    changed = request.model_copy(
        update={
            "mount": MountSnapshot(
                position="wall",
                target="chest",
                distance_direction="decreases_on_descent",
            )
        }
    )
    with factory() as db, pytest.raises(SessionIdentityConflict):
        start_session(db, first_user, changed)


def test_concurrent_starts_choose_one_collector(factory):
    first_user, second_user, device_id = seed_device(factory)
    requests = [
        (first_user, request_for(device_id)),
        (second_user, request_for(device_id)),
    ]

    def attempt(user_and_request):
        user_id, request = user_and_request
        with factory() as db:
            try:
                start_session(db, user_id, request)
                return "started"
            except DeviceBusy:
                return "busy"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, requests))
    assert sorted(results) == ["busy", "started"]


def test_expired_reservation_releases_the_device(factory):
    first_user, second_user, device_id = seed_device(factory)
    first_request = request_for(device_id)
    with factory() as db:
        start_session(db, first_user, first_request)

    with factory.begin() as db:
        session = db.get(WorkoutSession, first_request.id)
        session.started_at = datetime.now(UTC) - timedelta(minutes=31)
        session.collection_deadline_at = datetime.now(UTC) - timedelta(minutes=1)

    with factory() as db:
        next_session, created = start_session(db, second_user, request_for(device_id))
    assert created
    assert next_session.participant_user_id == second_user
    with factory() as db:
        assert db.get(WorkoutSession, first_request.id).state == "interrupted"


def test_nonmember_cannot_start(factory):
    _, _, device_id = seed_device(factory)
    with factory() as db, pytest.raises(DeviceAccessDenied):
        start_session(db, uuid4(), request_for(device_id))


def test_database_rejects_a_second_collecting_session(factory):
    first_user, second_user, device_id = seed_device(factory)
    with factory() as db:
        start_session(db, first_user, request_for(device_id))

    with factory() as db, pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            WorkoutSession(
                id=uuid4(),
                device_id=device_id,
                participant_user_id=second_user,
                state="collecting",
                mount_snapshot_json={},
                collection_deadline_at=datetime.now(UTC) + timedelta(minutes=30),
            )
        )
        db.flush()


def test_measurement_shape_and_device_match_are_enforced(factory):
    first_user, _, device_id = seed_device(factory)
    request = request_for(device_id)
    with factory() as db:
        start_session(db, first_user, request)

    run_id = uuid4()
    with factory.begin() as db:
        db.add(
            DeviceRun(
                id=run_id,
                device_id=device_id,
                boot_token=uuid4().hex[:16],
                firmware_version="1.1",
                filter_version=1,
                protocol_version=1,
            )
        )

    def measurement(**overrides):
        fields = {
            "device_run_id": run_id,
            "sequence": 1,
            "device_id": device_id,
            "session_id": request.id,
            "connection_id": uuid4(),
            "device_uptime_ms": 500,
            "status": "valid",
            "raw_distance_mm": 450,
            "filtered_distance_mm": 450,
            "filtered_held": False,
            "phone_received_at": datetime.now(UTC),
            "phone_elapsed_ms": 500,
            "ingest_revision": 1,
            "payload_hash": "0" * 64,
        }
        fields.update(overrides)
        return Measurement(**fields)

    with factory() as db, pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            measurement(status="no_echo", raw_distance_mm=0, filtered_distance_mm=None)
        )
        db.flush()

    other_user, _, other_device_id = seed_device(factory)
    other_request = request_for(other_device_id)
    with factory() as db:
        start_session(db, other_user, other_request)
    with factory() as db, pytest.raises(IntegrityError), db.begin_nested():
        db.add(measurement(session_id=other_request.id))
        db.flush()


def test_health_and_openapi_do_not_require_a_database_connection():
    settings = Settings(
        database_url="postgresql+psycopg://unused@localhost/unused",
        allowed_pwa_origin="http://localhost:5173",
        auth_issuer=None,
        auth_audience=None,
        auth_jwks_url=None,
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/health").json() == {"status": "ok"}
        assert "/v1/health" in client.get("/openapi.json").json()["paths"]


def test_bearer_token_requires_signature_issuer_audience_and_registered_subject(
    factory,
):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    keys = SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=public_key)
    )
    settings = Settings(
        database_url="postgresql+psycopg://unused@localhost/unused",
        allowed_pwa_origin="http://localhost:5173",
        auth_issuer="https://issuer.example.test/",
        auth_audience="fitnessbench-api",
        auth_jwks_url="https://issuer.example.test/keys",
    )
    user_id = uuid4()
    subject = f"test:{user_id}"
    with factory.begin() as db:
        db.add(User(id=user_id, auth_subject=subject))

    def bearer(signing_key=None, **changes):
        now = int(datetime.now(UTC).timestamp())
        claims = {
            "sub": subject,
            "iss": settings.auth_issuer,
            "aud": settings.auth_audience,
            "iat": now - 1,
            "exp": now + 600,
        }
        claims.update(changes)
        token = jwt.encode(
            claims,
            signing_key or private_key,
            algorithm="RS256",
            headers={"kid": "test"},
        )
        return f"Bearer {token}"

    with factory() as db:
        assert authenticated_user(db, bearer(), settings, keys).id == user_id
        for invalid in [
            bearer(aud="another-api"),
            bearer(iss="https://attacker.example.test/"),
            bearer(exp=0),
            bearer(
                signing_key=rsa.generate_private_key(
                    public_exponent=65537, key_size=2048
                )
            ),
        ]:
            with pytest.raises(HTTPException) as error:
                authenticated_user(db, invalid, settings, keys)
            assert error.value.status_code == 401

        with pytest.raises(HTTPException) as error:
            authenticated_user(db, bearer(sub="not-registered"), settings, keys)
        assert error.value.status_code == 403

        class UnavailableKeys:
            def get_signing_key_from_jwt(self, _token):
                raise PyJWKClientConnectionError("key service unavailable")

        with pytest.raises(HTTPException) as error:
            authenticated_user(db, bearer(), settings, UnavailableKeys())
        assert error.value.status_code == 503


def test_production_configuration_requires_authentication(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused@localhost/unused")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("AUTH_JWKS_URL", raising=False)
    with pytest.raises(RuntimeError, match="Production requires"):
        Settings.from_environment()


def test_native_only_production_configuration_does_not_enable_browser_cors(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused@localhost/unused")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_ISSUER", "https://project.supabase.co/auth/v1")
    monkeypatch.setenv("AUTH_AUDIENCE", "authenticated")
    monkeypatch.setenv(
        "AUTH_JWKS_URL", "https://project.supabase.co/auth/v1/.well-known/jwks.json"
    )
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "ES256")
    monkeypatch.delenv("ALLOWED_PWA_ORIGIN", raising=False)
    settings = Settings.from_environment()
    assert settings.allowed_pwa_origin is None
    assert settings.auth_algorithm == "ES256"
    assert not any(
        middleware.cls.__name__ == "CORSMiddleware"
        for middleware in create_app(settings).user_middleware
    )


def test_es256_tokens_require_the_configured_algorithm():
    private_key = ec.generate_private_key(ec.SECP256R1())
    keys = SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(
            key=private_key.public_key()
        )
    )
    settings = Settings(
        database_url="postgresql+psycopg://unused@localhost/unused",
        allowed_pwa_origin="https://fitness.example",
        auth_issuer="https://project.supabase.co/auth/v1",
        auth_audience="authenticated",
        auth_jwks_url="https://project.supabase.co/auth/v1/.well-known/jwks.json",
        auth_algorithm="ES256",
    )
    now = int(datetime.now(UTC).timestamp())
    token = jwt.encode(
        {
            "sub": "test-user",
            "iss": settings.auth_issuer,
            "aud": settings.auth_audience,
            "iat": now - 1,
            "exp": now + 600,
        },
        private_key,
        algorithm="ES256",
        headers={"kid": "test"},
    )
    user = SimpleNamespace(id=uuid4())
    db = SimpleNamespace(scalar=lambda _query: user)
    assert authenticated_user(db, f"Bearer {token}", settings, keys) is user
    with pytest.raises(HTTPException) as error:
        authenticated_user(
            db,
            f"Bearer {token}",
            Settings(**{**vars(settings), "auth_algorithm": "RS256"}),
            keys,
        )
    assert error.value.status_code == 401
