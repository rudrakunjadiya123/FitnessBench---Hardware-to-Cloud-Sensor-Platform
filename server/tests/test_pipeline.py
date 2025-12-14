"""One HTTP journey with real token validation and PostgreSQL transactions."""

import os
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.config import Settings
from app.database import make_engine, make_session_factory
from app.main import create_app
from app.models import Device, DeviceMembership, User


@pytest.fixture(scope="module")
def factory():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set TEST_DATABASE_URL to an isolated migrated PostgreSQL database."
        )
    if not make_url(url).database.endswith("_test"):
        pytest.fail("Pipeline test requires a database ending in _test.")
    engine = make_engine(url)
    yield make_session_factory(engine)
    engine.dispose()


def test_signed_token_to_immutable_report_and_shared_device_handover(
    factory, monkeypatch
):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        "app.auth.signing_keys",
        lambda _url: SimpleNamespace(
            get_signing_key_from_jwt=lambda _token: SimpleNamespace(
                key=private_key.public_key()
            )
        ),
    )
    settings = Settings(
        database_url=os.environ["TEST_DATABASE_URL"],
        allowed_pwa_origin="http://localhost:5173",
        auth_issuer="https://issuer.example.test/",
        auth_audience="fitnessbench-api",
        auth_jwks_url="https://issuer.example.test/keys",
    )
    first = User(id=uuid4(), auth_subject=f"pilot:{uuid4()}")
    second = User(id=uuid4(), auth_subject=f"pilot:{uuid4()}")
    device = Device(id=uuid4(), hardware_id=uuid4().hex[:16], display_name="Pilot Nano")
    with factory.begin() as db:
        db.add_all([first, second, device])
        db.flush()
        db.add_all(
            [
                DeviceMembership(device_id=device.id, user_id=first.id, role="member"),
                DeviceMembership(device_id=device.id, user_id=second.id, role="member"),
            ]
        )

    def auth(user):
        now = int(datetime.now(UTC).timestamp())
        token = jwt.encode(
            {
                "sub": user.auth_subject,
                "iss": settings.auth_issuer,
                "aud": settings.auth_audience,
                "iat": now,
                "exp": now + 600,
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "pilot"},
        )
        return {"Authorization": f"Bearer {token}"}

    session_id = str(uuid4())
    start = {
        "id": session_id,
        "device_id": str(device.id),
        "mount": {
            "position": "floor",
            "target": "chest",
            "distance_direction": "decreases_on_descent",
        },
    }
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/me", headers=auth(first)).json()["id"] == str(first.id)
        assert client.get("/v1/devices", headers=auth(first)).json()[0]["available"]
        assert (
            client.post("/v1/sessions", headers=auth(first), json=start).status_code
            == 201
        )
        assert (
            client.post("/v1/sessions", headers=auth(first), json=start).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/sessions", headers=auth(second), json={**start, "id": str(uuid4())}
            ).status_code
            == 409
        )

        run = {
            "hardware_id": device.hardware_id,
            "boot_token": uuid4().hex[:16],
            "firmware_version": "1.1",
            "filter_version": 1,
            "protocol_version": 1,
        }
        received_at = datetime.now(UTC).isoformat()
        batch = {
            "batch_id": str(uuid4()),
            "device_run": run,
            "samples": [
                {
                    "sequence": sequence,
                    "device_uptime_ms": sequence * 500,
                    "status": "valid",
                    "raw_distance_mm": distance,
                    "filtered_distance_mm": distance,
                    "filtered_held": False,
                    "connection_id": str(uuid4()),
                    "phone_received_at": received_at,
                    "phone_elapsed_ms": sequence * 500,
                }
                for sequence, distance in [(1, 500), (2, 400), (4, 300)]
            ],
        }
        path = f"/v1/sessions/{session_id}"
        receipt = client.post(f"{path}/batches", headers=auth(first), json=batch)
        assert receipt.status_code == 200, receipt.text
        assert receipt.json()["inserted_samples"] == 3
        assert (
            client.post(f"{path}/batches", headers=auth(first), json=batch).json()
            == receipt.json()
        )
        with TestClient(create_app(settings)) as restarted_api:
            assert (
                restarted_api.post(
                    f"{path}/batches", headers=auth(first), json=batch
                ).json()
                == receipt.json()
            )
        assert (
            client.get(f"{path}/metrics", headers=auth(first)).json()[
                "missing_sequence_count"
            ]
            == 1
        )

        stop = {
            "client_collection_ended_at": datetime.now(UTC).isoformat(),
            "reason": "user_finished",
        }
        assert (
            client.post(f"{path}/stop", headers=auth(first), json=stop).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/sessions", headers=auth(second), json={**start, "id": str(uuid4())}
            ).status_code
            == 201
        )
        report = client.post(
            f"{path}/finalize", headers=auth(first), json={"client_queue_drained": True}
        )
        assert report.status_code == 200, report.text
        assert report.json()["rep_count"] is None
        assert report.json()["quality_metrics"]["sequence_gap_sizes"] == [1]
        assert client.get(f"{path}/report", headers=auth(second)).status_code == 404
        assert (
            len(client.get(f"{path}/measurements", headers=auth(first)).json()["items"])
            == 3
        )
