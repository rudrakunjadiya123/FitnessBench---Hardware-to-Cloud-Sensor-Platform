import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.config import Settings
from app.database import make_engine, make_session_factory
from app.main import create_app
from app.models import (
    DeletedMeasurementKey,
    Device,
    DeviceMembership,
    DeviceRun,
    Measurement,
    Report,
    User,
    WorkoutSession,
)
from app.routes.common import current_user


@pytest.fixture(scope="module")
def factory():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to an isolated PostgreSQL test database.")
    if not make_url(url).database.endswith("_test"):
        pytest.fail("Integration tests require a database ending in _test.")
    engine = make_engine(url)
    yield make_session_factory(engine)
    engine.dispose()


def client_for(factory, user):
    app = create_app(
        Settings(
            database_url=os.environ["TEST_DATABASE_URL"],
            allowed_pwa_origin="http://localhost:5173",
            auth_issuer=None,
            auth_audience=None,
            auth_jwks_url=None,
        )
    )
    app.dependency_overrides[current_user] = lambda: user
    return TestClient(app)


def seed(factory):
    user = User(id=uuid4(), auth_subject=f"api:{uuid4()}")
    other = User(id=uuid4(), auth_subject=f"api:{uuid4()}")
    device = Device(id=uuid4(), hardware_id=uuid4().hex[:16], display_name="Test Nano")
    with factory.begin() as db:
        db.add_all([user, other, device])
        db.flush()
        db.add_all(
            [
                DeviceMembership(device_id=device.id, user_id=user.id, role="member"),
                DeviceMembership(device_id=device.id, user_id=other.id, role="member"),
            ]
        )
    return user, other, device


def start(client, device):
    request = {
        "id": str(uuid4()),
        "device_id": str(device.id),
        "mount": {
            "position": "floor",
            "target": "chest",
            "distance_direction": "decreases_on_descent",
        },
    }
    response = client.post("/v1/sessions", json=request)
    assert response.status_code == 201, response.text
    return request


def batch(device, sequence=1):
    return {
        "batch_id": str(uuid4()),
        "device_run": {
            "hardware_id": device.hardware_id,
            "boot_token": uuid4().hex[:16],
            "firmware_version": "1.1",
            "filter_version": 1,
            "protocol_version": 1,
        },
        "samples": [
            {
                "sequence": sequence,
                "device_uptime_ms": 500,
                "status": "valid",
                "raw_distance_mm": 420,
                "filtered_distance_mm": 425,
                "filtered_held": False,
                "connection_id": str(uuid4()),
                "phone_received_at": datetime.now(UTC).isoformat(),
                "phone_elapsed_ms": 500,
            }
        ],
    }


def test_batch_retry_conflict_stop_and_owner_isolation(factory):
    user, other, device = seed(factory)
    with (
        client_for(factory, user) as client,
        client_for(factory, other) as other_client,
    ):
        request = start(client, device)
        session_id = request["id"]
        assert client.post("/v1/sessions", json=request).status_code == 200
        assert other_client.get(f"/v1/sessions/{session_id}").status_code == 404
        assert other_client.get(f"/v1/sessions/{session_id}/metrics").status_code == 404
        assert (
            other_client.post(
                "/v1/sessions", json={**request, "id": str(uuid4())}
            ).status_code
            == 409
        )

        path = f"/v1/sessions/{session_id}/batches"
        first = batch(device)
        receipt = client.post(path, json=first)
        assert receipt.status_code == 200, receipt.text
        assert receipt.json()["inserted_samples"] == 1
        assert client.post(path, json=first).json() == receipt.json()
        assert client.get(f"/v1/sessions/{session_id}/metrics").json() == {
            "sample_status_counts": {"valid": 1, "no_echo": 0, "invalid_echo": 0},
            "sequence_gap_sizes": [],
            "missing_sequence_count": 0,
            "committed_batch_count": 1,
            "inserted_sample_count": 1,
            "deduplicated_sample_count": 0,
        }

        changed = {
            **first,
            "batch_id": str(uuid4()),
            "samples": [{**first["samples"][0], "raw_distance_mm": 430}],
        }
        conflict = client.post(path, json=changed)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "SAMPLE_CONFLICT"
        assert (
            client.post(
                path,
                json={
                    **first,
                    "samples": [{**first["samples"][0], "raw_distance_mm": 430}],
                },
            ).status_code
            == 409
        )

        with factory() as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(Measurement)
                    .where(Measurement.session_id == session_id)
                )
                == 1
            )
            assert db.get(WorkoutSession, session_id).data_revision == 1

        stop = {
            "client_collection_ended_at": datetime.now(UTC).isoformat(),
            "reason": "user_finished",
        }
        stopped = client.post(f"/v1/sessions/{session_id}/stop", json=stop)
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["state"] == "uploading"
        assert (
            client.post(f"/v1/sessions/{session_id}/stop", json=stop).status_code == 200
        )
        assert (
            client.post(
                f"/v1/sessions/{session_id}/stop",
                json={**stop, "reason": "collector_interrupted"},
            ).status_code
            == 409
        )
        assert (
            other_client.post(
                "/v1/sessions", json={**request, "id": str(uuid4())}
            ).status_code
            == 201
        )

        finalize_path = f"/v1/sessions/{session_id}/finalize"
        first_report = client.post(finalize_path, json={"client_queue_drained": True})
        assert first_report.status_code == 200, first_report.text
        assert first_report.json()["input_revision"] == 1
        assert first_report.json()["rep_count"] is None
        assert first_report.json()["status"] == "insufficient_data"
        assert (
            client.post(finalize_path, json={"client_queue_drained": True}).json()
            == first_report.json()
        )
        assert other_client.get(f"/v1/sessions/{session_id}/report").status_code == 404

        late = batch(device, 2)
        late["device_run"] = first["device_run"]
        assert client.post(path, json=late).json()["data_revision"] == 2
        assert (
            client.get(f"/v1/sessions/{session_id}/report").json()["report_stale"]
            is True
        )
        second_report = client.post(finalize_path, json={"client_queue_drained": True})
        assert second_report.json()["input_revision"] == 2
        assert second_report.json()["report_id"] != first_report.json()["report_id"]
        assert (
            client.get(f"/v1/sessions/{session_id}/report").json()["report"][
                "report_id"
            ]
            == second_report.json()["report_id"]
        )
        assert (
            len(client.get(f"/v1/sessions/{session_id}/reports").json()["items"]) == 2
        )
        history_page = client.get(f"/v1/sessions/{session_id}/reports?limit=1").json()
        assert len(history_page["items"]) == 1
        assert (
            len(
                client.get(
                    f"/v1/sessions/{session_id}/reports?limit=1&cursor={history_page['next_cursor']}"
                ).json()["items"]
            )
            == 1
        )
        assert (
            len(
                client.get(
                    f"/v1/sessions/{session_id}/measurements?through_revision=1"
                ).json()["items"]
            )
            == 1
        )
        with factory.begin() as db:
            db.get(WorkoutSession, session_id).upload_deadline_at = datetime.now(
                UTC
            ) - timedelta(seconds=1)
        assert client.post(path, json=first).json() == receipt.json()
        assert client.post(path, json=batch(device, 3)).status_code == 409


def test_expired_collection_does_not_open_a_new_upload_day(factory):
    user, _, device = seed(factory)
    with client_for(factory, user) as client:
        request = start(client, device)
        with factory.begin() as db:
            session = db.get(WorkoutSession, request["id"])
            session.started_at = datetime.now(UTC) - timedelta(days=3)
            session.collection_deadline_at = datetime.now(UTC) - timedelta(
                days=3, minutes=-30
            )
        stop = {
            "client_collection_ended_at": datetime.now(UTC).isoformat(),
            "reason": "collector_interrupted",
        }
        assert (
            client.post(f"/v1/sessions/{request['id']}/stop", json=stop).status_code
            == 409
        )
        assert (
            client.post(
                f"/v1/sessions/{request['id']}/batches", json=batch(device)
            ).status_code
            == 409
        )


def test_report_requires_stop_and_never_calls_empty_evidence_zero_reps(factory):
    user, _, device = seed(factory)
    with client_for(factory, user) as client:
        request = start(client, device)
        path = f"/v1/sessions/{request['id']}"
        assert client.get(f"{path}/report").json()["status"] == "pending"
        assert (
            client.post(
                f"{path}/finalize", json={"client_queue_drained": True}
            ).status_code
            == 409
        )
        stop = {
            "client_collection_ended_at": datetime.now(UTC).isoformat(),
            "reason": "user_finished",
        }
        assert client.post(f"{path}/stop", json=stop).status_code == 200
        assert (
            client.post(
                f"{path}/finalize", json={"client_queue_drained": False}
            ).status_code
            == 409
        )
        report = client.post(
            f"{path}/finalize", json={"client_queue_drained": True}
        ).json()
        assert report["input_revision"] == 0
        assert report["status"] == "insufficient_data"
        assert report["rep_count"] is None
        assert "no_samples" in report["quality_metrics"]["reasons"]


def test_delete_removes_evidence_and_blocks_saved_phone_retries(factory):
    user, other, device = seed(factory)
    with (
        client_for(factory, user) as client,
        client_for(factory, other) as other_client,
    ):
        request = start(client, device)
        session_id = request["id"]
        path = f"/v1/sessions/{session_id}"
        first = batch(device)
        assert client.post(f"{path}/batches", json=first).status_code == 200
        assert (
            client.post(
                f"{path}/stop",
                json={
                    "client_collection_ended_at": datetime.now(UTC).isoformat(),
                    "reason": "user_finished",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"{path}/finalize", json={"client_queue_drained": True}
            ).status_code
            == 200
        )
        assert other_client.delete(path).status_code == 404
        assert client.delete(path).status_code == 204
        assert client.delete(path).status_code == 404
        assert client.get(path).status_code == 404
        assert client.get(f"{path}/report").status_code == 404
        assert client.get(f"{path}/measurements").status_code == 404
        assert not any(
            item["id"] == session_id
            for item in client.get("/v1/sessions").json()["items"]
        )
        assert client.post("/v1/sessions", json=request).status_code == 409
        assert client.post(f"{path}/batches", json=first).status_code == 404

        with factory() as db:
            tombstone = db.get(WorkoutSession, session_id)
            assert tombstone.state == "deleted"
            assert tombstone.mount_snapshot_json == {}
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(Measurement)
                    .where(Measurement.session_id == session_id)
                )
                == 0
            )
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(Report)
                    .where(Report.session_id == session_id)
                )
                == 0
            )
            assert (
                db.scalar(
                    select(DeletedMeasurementKey)
                    .join(
                        DeviceRun, DeletedMeasurementKey.device_run_id == DeviceRun.id
                    )
                    .where(DeviceRun.boot_token == first["device_run"]["boot_token"])
                )
                is not None
            )

        next_request = start(other_client, device)
        replay = {**first, "batch_id": str(uuid4())}
        response = other_client.post(
            f"/v1/sessions/{next_request['id']}/batches", json=replay
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "SAMPLE_DELETED"
