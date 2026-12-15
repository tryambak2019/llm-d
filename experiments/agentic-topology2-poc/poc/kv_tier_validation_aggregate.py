"""Combine the two independent 24 GiB retention lifecycles."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .kv_tier_validation_config import load_kv_tier_validation_config


def build_aggregate(lifecycle_dirs: list[Path]) -> dict[str, Any]:
    config = load_kv_tier_validation_config()
    reports = [
        json.loads((directory / "kv-tier-validation-report.json").read_text())
        for directory in lifecycle_dirs
    ]
    indices = sorted(report["lifecycle_index"] for report in reports)
    function_ids = [
        report["modal_function_ids"][0]
        for report in reports
        if len(report["modal_function_ids"]) == 1
    ]
    task_ids = [
        report["modal_task_ids"][0]
        for report in reports
        if len(report["modal_task_ids"]) == 1
    ]
    app_ids = [
        report["modal_app"]["app_id"] for report in reports if report.get("modal_app")
    ]
    aggregate_gpu_seconds = sum(
        report.get("gpu_upper_bound_seconds", 0) for report in reports
    )
    aggregate_gpu_cost = sum(
        report.get("estimated_gpu_cost_usd", 0) for report in reports
    )
    aggregate_memory_cost = sum(
        report.get("estimated_memory_cost_usd", 0) for report in reports
    )
    aggregate_cpu_cost = sum(
        report.get("estimated_cpu_cost_usd", 0) for report in reports
    )
    aggregate_modal_cost = aggregate_gpu_cost + aggregate_memory_cost + aggregate_cpu_cost
    independent = len(function_ids) == len(reports) == len(set(function_ids)) and len(
        task_ids
    ) == len(reports) == len(set(task_ids))
    checks = {
        "two-valid-lifecycles": len(reports) == config["valid_lifecycles_required"]
        and all(report["lifecycle_valid"] for report in reports),
        "lifecycle-indices": indices == [1, 2],
        "forward-and-reverse-orders": sorted(
            report["replay_order"] for report in reports
        )
        == sorted(config["replay_orders"]),
        "independent-container-lifecycles": independent,
        "independent-app-lifecycles": len(app_ids) == len(reports) == len(set(app_ids)),
        "both-lifecycles-passed": len(reports) == 2
        and all(report["lifecycle_passed"] for report in reports),
        "aggregate-gpu-seconds-cap": aggregate_gpu_seconds
        <= config["cost"]["maximum_aggregate_gpu_seconds"],
        "aggregate-gpu-cost-cap": aggregate_gpu_cost
        <= config["cost"]["maximum_aggregate_gpu_usd"],
        "aggregate-modal-cost-cap": aggregate_modal_cost
        <= config["cost"]["maximum_aggregate_modal_usd"],
    }
    stop_reasons = [name for name, passed in checks.items() if not passed]
    passed = not stop_reasons
    report = {
        "schema_version": 1,
        "cpu_offload_bytes": config["cpu_offload_bytes"],
        "modal_memory_bytes": config["modal_memory_bytes"],
        "session_count": config["session_count"],
        "pressure_requests": config["pressure_requests"],
        "lifecycle_count": len(reports),
        "lifecycle_indices": indices,
        "modal_function_ids": function_ids,
        "modal_task_ids": task_ids,
        "modal_app_ids": app_ids,
        "aggregate_gpu_upper_bound_seconds": aggregate_gpu_seconds,
        "estimated_aggregate_gpu_cost_usd": aggregate_gpu_cost,
        "estimated_aggregate_memory_cost_usd": aggregate_memory_cost,
        "estimated_aggregate_cpu_cost_usd": aggregate_cpu_cost,
        "estimated_aggregate_modal_cost_usd": aggregate_modal_cost,
        "aggregate_modal_cost_headroom_usd": (
            config["cost"]["maximum_aggregate_modal_usd"] - aggregate_modal_cost
        ),
        "checks": checks,
        "validation_passed": passed,
        "stop_reasons": stop_reasons,
        "conclusion": (
            "Two separately initialized lifecycles completely restored all four "
            "seeded prefixes at replay time after twenty unique approximately 8K "
            "pressure requests and one negative-control request while completing "
            "under the exact enforced 44 GiB memory ceiling on the pinned "
            "L4/model/image configuration."
            if passed
            else "The two-lifecycle 24 GiB retention validation did not pass."
        ),
        "confidence": "9/10 for the bounded statement" if passed else None,
        "interpretation_limits": [
            "not production sessions-per-chip sizing",
            "not p95 or p99 reliability evidence",
            "not evidence for other models, contexts, or pressure workloads",
            "successful operation under an enforced ceiling is not an observed-peak claim",
            "the immediate Modal estimate uses pinned requested resources; provider billing exports are retained for final reconciliation",
        ],
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("lifecycle_dirs", nargs=2, type=Path)
    args = parser.parse_args()
    report = build_aggregate(args.lifecycle_dirs)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
