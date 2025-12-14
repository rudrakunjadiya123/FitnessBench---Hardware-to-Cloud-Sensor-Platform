"""Validate labeled phone exports before using them to tune a rep detector."""

import argparse
import json
from itertools import pairwise
from pathlib import Path


class InvalidTrace(ValueError):
    pass


def inspect_trace(document: dict) -> dict:
    if document.get("format") != "fitnessbench-labeled-trace-v1":
        raise InvalidTrace("Unsupported trace format")
    label = document.get("observed_rep_count")
    if type(label) is not int or not 0 <= label <= 1000:
        raise InvalidTrace("Observed rep count must be an integer from 0 to 1000")
    session = document.get("session")
    report = document.get("report")
    measurements = document.get("measurements")
    if not isinstance(session, dict) or not isinstance(report, dict):
        raise InvalidTrace("Session and report are required")
    if not isinstance(measurements, list):
        raise InvalidTrace("Measurements must be a list")
    if not session.get("id") or session.get("id") != report.get("session_id"):
        raise InvalidTrace("Report belongs to a different session")
    revision = report.get("input_revision")
    if type(revision) is not int or revision < 0:
        raise InvalidTrace("Invalid report revision")

    seen = set()
    by_run: dict[str, list[dict]] = {}
    status_counts = {"valid": 0, "no_echo": 0, "invalid_echo": 0}
    for row in measurements:
        if not isinstance(row, dict):
            raise InvalidTrace("Measurement must be an object")
        run, sequence = row.get("device_run_id"), row.get("sequence")
        uptime, status = row.get("device_uptime_ms"), row.get("status")
        ingest_revision = row.get("ingest_revision")
        if (
            not isinstance(run, str)
            or not run
            or type(sequence) is not int
            or sequence < 0
        ):
            raise InvalidTrace("Invalid measurement identity")
        if type(uptime) is not int or uptime < 0:
            raise InvalidTrace("Invalid device uptime")
        if type(ingest_revision) is not int or not 0 <= ingest_revision <= revision:
            raise InvalidTrace("Measurement is outside the report revision")
        if status not in status_counts:
            raise InvalidTrace("Unknown ping status")
        key = (run, sequence)
        if key in seen:
            raise InvalidTrace("Duplicate measurement identity")
        seen.add(key)
        status_counts[status] += 1
        by_run.setdefault(run, []).append(row)

    intervals = []
    missing = 0
    for rows in by_run.values():
        rows.sort(key=lambda row: row["sequence"])
        for previous, current in pairwise(rows):
            if current["device_uptime_ms"] <= previous["device_uptime_ms"]:
                raise InvalidTrace("Device uptime did not increase within a run")
            gap = current["sequence"] - previous["sequence"]
            missing += gap - 1
            if gap == 1:
                intervals.append(
                    current["device_uptime_ms"] - previous["device_uptime_ms"]
                )

    ordered_intervals = sorted(intervals)
    midpoint = len(ordered_intervals) // 2
    median_interval = (
        (ordered_intervals[midpoint - 1] + ordered_intervals[midpoint]) / 2
        if ordered_intervals and len(ordered_intervals) % 2 == 0
        else ordered_intervals[midpoint]
        if ordered_intervals
        else None
    )
    return {
        "session_id": session["id"],
        "report_revision": revision,
        "observed_rep_count": label,
        "pace": document.get("pace"),
        "measurement_count": len(measurements),
        "device_run_count": len(by_run),
        "status_counts": status_counts,
        "missing_notification_count": missing,
        "median_sample_interval_ms": median_interval,
        "max_sample_interval_ms": max(intervals) if intervals else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="PWA labeled JSON exports")
    args = parser.parse_args()
    for path in args.paths:
        try:
            summary = inspect_trace(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, InvalidTrace) as error:
            parser.error(f"{path}: {error}")
        print(json.dumps({"file": str(path), **summary}, sort_keys=True))


if __name__ == "__main__":
    main()
