import copy

import pytest

from app.labeled_traces import InvalidTrace, inspect_trace


def trace():
    return {
        "format": "fitnessbench-labeled-trace-v1",
        "observed_rep_count": 2,
        "pace": "normal",
        "session": {"id": "session-1"},
        "report": {"session_id": "session-1", "input_revision": 4},
        "measurements": [
            {
                "device_run_id": "run-1",
                "sequence": sequence,
                "device_uptime_ms": uptime,
                "ingest_revision": 4,
                "status": status,
            }
            for sequence, uptime, status in [
                (1, 500, "valid"),
                (2, 1000, "no_echo"),
                (4, 2000, "valid"),
            ]
        ],
    }


def test_summary_exposes_missing_packets_separately_from_failed_pings():
    result = inspect_trace(trace())
    assert result["observed_rep_count"] == 2
    assert result["status_counts"]["no_echo"] == 1
    assert result["missing_notification_count"] == 1
    assert result["median_sample_interval_ms"] == 500


@pytest.mark.parametrize(
    "change",
    [
        lambda doc: doc["measurements"].append(copy.deepcopy(doc["measurements"][0])),
        lambda doc: doc["measurements"][1].update(device_uptime_ms=500),
        lambda doc: doc["measurements"][0].update(ingest_revision=5),
        lambda doc: doc["report"].update(session_id="other"),
    ],
)
def test_rejects_inconsistent_evidence(change):
    document = trace()
    change(document)
    with pytest.raises(InvalidTrace):
        inspect_trace(document)
