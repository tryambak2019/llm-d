"""Run a fixed-arrival-rate 8K reliability study on one L4."""

from __future__ import annotations

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .performance_study import Study, percentile
from .reliability_config import load_reliability_config


def point_summary(
    records: list[dict[str, Any]], point: dict[str, Any]
) -> dict[str, Any]:
    completed = [record for record in records if record["error_type"] is None]
    started = min(record["scheduled_epoch"] for record in records)
    ended = max(record["completed_epoch"] for record in records)
    return {
        "concurrency_cap": point["concurrency_cap"],
        "offered_requests_per_second": point["offered_requests_per_second"],
        "request_count": len(records),
        "completed_count": len(completed),
        "error_count": len(records) - len(completed),
        "error_rate": (len(records) - len(completed)) / len(records),
        "elapsed_seconds": ended - started,
        "achieved_completions_per_second": len(completed) / (ended - started),
        "ttft_p50_seconds": percentile(
            [
                record["ttft_seconds"]
                for record in completed
                if record["ttft_seconds"] is not None
            ],
            0.5,
        ),
        "ttft_p95_seconds": percentile(
            [
                record["ttft_seconds"]
                for record in completed
                if record["ttft_seconds"] is not None
            ],
            0.95,
        ),
        "latency_p95_seconds": percentile(
            [record["latency_seconds"] for record in completed], 0.95
        ),
        "schedule_lag_p95_seconds": percentile(
            [record["schedule_lag_seconds"] for record in records], 0.95
        ),
        "schedule_lag_maximum_seconds": max(
            record["schedule_lag_seconds"] for record in records
        ),
        "scheduled_end_to_end_p95_seconds": percentile(
            [record["scheduled_end_to_end_seconds"] for record in records], 0.95
        ),
    }


def evaluate_points(
    summaries: list[dict[str, Any]], thresholds: dict[str, float]
) -> list[dict[str, Any]]:
    serial_p95 = summaries[0]["ttft_p95_seconds"]
    decisions = []
    for summary in summaries:
        reasons = []
        if summary["error_rate"] > thresholds["maximum_error_rate"]:
            reasons.append("error-rate")
        if (
            summary["schedule_lag_p95_seconds"]
            > thresholds["maximum_p95_schedule_lag_seconds"]
        ):
            reasons.append("client-schedule-lag")
        if serial_p95 is None or summary["ttft_p95_seconds"] is None:
            reasons.append("missing-ttft")
        elif summary["ttft_p95_seconds"] > (
            serial_p95 * thresholds["maximum_p95_ttft_multiplier"]
        ):
            reasons.append("ttft-slo")
        decisions.append(summary | {"stop_reasons": reasons, "passed": not reasons})
    return decisions


def run_point(
    study: Study, config: dict[str, Any], point: dict[str, Any], point_index: int
) -> list[dict[str, Any]]:
    concurrency = point["concurrency_cap"]
    for warmup in range(1, config["warmup_requests_per_point"] + 1):
        study.one_request(
            f"reliability-warmup-c{concurrency}",
            config["context_token_target"],
            config["max_output_tokens"],
            0.0,
            1,
            point_index,
            warmup,
        )

    count = config["measured_requests_per_point"]
    interval = 1.0 / point["offered_requests_per_second"]
    start_monotonic = time.monotonic() + 1.0
    start_epoch = time.time() + 1.0
    semaphore = threading.Semaphore(concurrency)

    def invoke(slot: int) -> dict[str, Any]:
        scheduled_monotonic = start_monotonic + ((slot - 1) * interval)
        scheduled_epoch = start_epoch + ((slot - 1) * interval)
        time.sleep(max(0.0, scheduled_monotonic - time.monotonic()))
        with semaphore:
            return study.one_request(
                f"reliability-c{concurrency}",
                config["context_token_target"],
                config["max_output_tokens"],
                0.0,
                concurrency,
                point_index,
                slot,
                scheduled_epoch=scheduled_epoch,
            )

    with ThreadPoolExecutor(max_workers=count) as executor:
        return list(executor.map(invoke, range(1, count + 1)))


def run(output_dir: Path) -> dict[str, Any]:
    config = load_reliability_config()
    output_dir.mkdir(parents=True, exist_ok=True)
    study = Study(output_dir, config)
    summaries = []
    for index, point in enumerate(config["points"], start=1):
        records = run_point(study, config, point, index)
        summaries.append(point_summary(records, point))
    decisions = evaluate_points(summaries, config["thresholds"])
    report = {
        "schema_version": 1,
        "scope": "8K fixed-arrival-rate L4 reliability gate",
        "completed_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.monotonic() - study.started,
        "model": config["model"],
        "gpu": config["gpu"],
        "context_token_target": config["context_token_target"],
        "measured_requests_per_point": config["measured_requests_per_point"],
        "decisions": decisions,
        "passed": all(decision["passed"] for decision in decisions),
        "credentials_recorded": False,
        "response_text_recorded": False,
    }
    (output_dir / "reliability-study.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.output_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
