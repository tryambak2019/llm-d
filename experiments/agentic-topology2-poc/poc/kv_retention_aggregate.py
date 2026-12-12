"""Consolidate independently initialized retention points into a boundary."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def build_boundary_report(point_dirs: list[Path]) -> dict[str, Any]:
    reports = [
        json.loads((directory / "kv-retention-report.json").read_text())
        for directory in point_dirs
    ]
    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        grouped[report["session_count"]].append(report)
    points = {
        str(count): {
            "independent_lifecycles": len(rows),
            "passes": sum(row["retention_point_passed"] for row in rows),
            "load_bytes": [row["connector_load_bytes_observed_total"] for row in rows],
            "external_hits": [
                row["external_prefix_cache_hits_observed"] for row in rows
            ],
            "fully_retained_replays": [
                row.get("replay_requests_fully_retained") for row in rows
            ],
            "partially_retained_replays": [
                row.get("replay_requests_partially_retained") for row in rows
            ],
            "replay_ttft_median_seconds": [
                row["replay_ttft_median_seconds"] for row in rows
            ],
            "replay_latency_median_seconds": [
                row["replay_latency_median_seconds"] for row in rows
            ],
            "all_prompt_contracts_passed": all(
                row["prompt_token_contract_passed"] for row in rows
            ),
            "total_replay_errors": sum(row["replay_errors"] for row in rows),
            "total_allocation_failures": sum(
                row["offload_allocation_failures_observed"] for row in rows
            ),
        }
        for count, rows in sorted(grouped.items())
    }
    confirmed_hits = [
        count
        for count, rows in grouped.items()
        if len(rows) >= 2 and all(row["retention_point_passed"] for row in rows)
    ]
    confirmed_misses = [
        count
        for count, rows in grouped.items()
        if len(rows) >= 2 and not any(row["retention_point_passed"] for row in rows)
    ]
    lower = max(confirmed_hits) if confirmed_hits else None
    upper = min(
        (count for count in confirmed_misses if lower is None or count > lower),
        default=None,
    )
    boundary_confirmed = lower is not None and upper is not None
    report = {
        "schema_version": 2,
        "points": points,
        "confirmed_retained_session_lower_bound": lower,
        "confirmed_miss_session_upper_bound": upper,
        "boundary_confirmed": boundary_confirmed,
        "conclusion": (
            f"complete retention is confirmed at {lower} session(s) and absent at "
            f"{upper} sessions under fixed 20-by-8K pressure; the untested exact "
            "transition lies between those points"
            if boundary_confirmed
            else "the available independent lifecycles do not confirm a boundary"
        ),
        "interpretation_limits": [
            "the result applies to the pinned model, L4, 20 GiB CPU tier, and pressure",
            "partial-prefix evidence does not count as complete session retention",
            "untested session counts between the confirmed hit and miss are unresolved",
            "two lifecycles per boundary point are mechanism repeatability, not an SLO sample",
        ],
        "credentials_recorded": False,
        "prompt_or_response_text_recorded": False,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--point-dir", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build_boundary_report(args.point_dir)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
