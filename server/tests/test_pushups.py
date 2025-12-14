from app.pushups import SampleEvidence, analyze


def sample(sequence, status="valid", raw=400, filtered=405, run="boot-a"):
    return SampleEvidence(
        run_id=run,
        sequence=sequence,
        status=status,
        raw_distance_mm=raw,
        filtered_distance_mm=filtered,
        filtered_held=status != "valid" and filtered is not None,
    )


def test_complete_looking_trace_does_not_claim_unvalidated_reps():
    # These distances resemble movement, but no labeled sensor traces establish thresholds.
    trace = [
        sample(index, raw=distance, filtered=distance)
        for index, distance in enumerate(
            [500, 430, 350, 290, 360, 450, 510, 430, 300, 490],
            start=1,
        )
    ]
    first = analyze(trace, [], {"position": "floor", "target": "chest"})
    assert first == analyze(trace, [], {"position": "floor", "target": "chest"})
    assert first.status == "insufficient_data"
    assert first.rep_count is None
    assert first.metrics["valid_segment_lengths"] == [10]
    assert first.metrics["reasons"] == ["rep_detector_not_validated"]


def test_failed_ping_and_missing_notification_are_distinct():
    trace = [
        sample(1),
        sample(2, status="no_echo", raw=None, filtered=405),
        sample(5),
        sample(6, status="invalid_echo", raw=None, filtered=None),
        sample(7, run="boot-b"),
    ]
    result = analyze(trace, ["ble_disconnected"], {})
    assert result.metrics["status_counts"] == {
        "valid": 3,
        "no_echo": 1,
        "invalid_echo": 1,
    }
    assert result.metrics["sequence_gap_sizes"] == [2]
    assert result.metrics["valid_segment_lengths"] == [1, 1, 1]
    assert "collection_interrupted" in result.metrics["reasons"]
    assert result.rep_count is None


def test_empty_trace_has_no_zero_rep_claim():
    result = analyze([], [], {})
    assert result.metrics["valid_fraction"] is None
    assert result.metrics["reasons"] == [
        "rep_detector_not_validated",
        "no_samples",
        "no_valid_distance",
    ]
    assert result.rep_count is None
