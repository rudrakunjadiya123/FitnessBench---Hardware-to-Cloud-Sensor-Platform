"""Conservative evidence summary for push-up sessions.

Counting thresholds are intentionally absent until labeled sensor traces exist.
"""

from dataclasses import dataclass

ALGORITHM_VERSION = "pushup-evidence-v1"


@dataclass(frozen=True)
class SampleEvidence:
    run_id: str
    sequence: int
    status: str
    raw_distance_mm: int | None
    filtered_distance_mm: int | None
    filtered_held: bool


@dataclass(frozen=True)
class AnalysisResult:
    status: str
    rep_count: int | None
    metrics: dict


def analyze(
    samples: list[SampleEvidence], event_types: list[str], mount: dict
) -> AnalysisResult:
    """Summarize transport and measurement evidence without inventing a rep count."""
    by_run: dict[str, list[SampleEvidence]] = {}
    for sample in samples:
        by_run.setdefault(sample.run_id, []).append(sample)

    status_counts = {"valid": 0, "no_echo": 0, "invalid_echo": 0}
    valid_segments: list[int] = []
    sequence_gap_sizes: list[int] = []
    divergence: list[int] = []
    for run_samples in by_run.values():
        segment_length = 0
        previous_sequence: int | None = None
        for sample in sorted(run_samples, key=lambda item: item.sequence):
            if (
                previous_sequence is not None
                and sample.sequence > previous_sequence + 1
            ):
                sequence_gap_sizes.append(sample.sequence - previous_sequence - 1)
            continuous = (
                previous_sequence is not None
                and sample.sequence == previous_sequence + 1
            )
            if sample.status == "valid":
                if segment_length and not continuous:
                    valid_segments.append(segment_length)
                    segment_length = 0
                segment_length += 1
                if (
                    sample.raw_distance_mm is not None
                    and sample.filtered_distance_mm is not None
                ):
                    divergence.append(
                        abs(sample.raw_distance_mm - sample.filtered_distance_mm)
                    )
            elif segment_length:
                valid_segments.append(segment_length)
                segment_length = 0
            status_counts[sample.status] += 1
            previous_sequence = sample.sequence
        if segment_length:
            valid_segments.append(segment_length)

    reasons = ["rep_detector_not_validated"]
    if not samples:
        reasons.append("no_samples")
    if status_counts["valid"] == 0:
        reasons.append("no_valid_distance")
    if sequence_gap_sizes:
        reasons.append("missing_notifications")
    if status_counts["no_echo"] or status_counts["invalid_echo"]:
        reasons.append("failed_pings")
    if len(by_run) > 1:
        reasons.append("multiple_device_runs")
    if any(
        kind in {"ble_disconnected", "page_hidden", "collector_interrupted"}
        for kind in event_types
    ):
        reasons.append("collection_interrupted")

    return AnalysisResult(
        status="insufficient_data",
        rep_count=None,
        metrics={
            "reasons": reasons,
            "sample_count": len(samples),
            "status_counts": status_counts,
            "valid_fraction": status_counts["valid"] / len(samples)
            if samples
            else None,
            "valid_segment_lengths": valid_segments,
            "sequence_gap_sizes": sequence_gap_sizes,
            "missing_sequence_count": sum(sequence_gap_sizes),
            "mean_raw_filtered_difference_mm": sum(divergence) / len(divergence)
            if divergence
            else None,
            "event_counts": {
                kind: event_types.count(kind) for kind in sorted(set(event_types))
            },
            "mount": mount,
        },
    )
