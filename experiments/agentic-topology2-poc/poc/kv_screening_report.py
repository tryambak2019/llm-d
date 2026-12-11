"""Evaluate the mixed-session KV policy screening study."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

from .kv_offload_report import metric_maximum
from .kv_screening_config import POLICIES, load_kv_screening_config
from .performance_study import percentile


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    successful = [row for row in rows if row["error_type"] is None]

    def values(field: str) -> list[float]:
        return [float(row[field]) for row in successful if row.get(field) is not None]

    user_visible = values("user_visible_resume_seconds")
    return {
        "requests": len(rows),
        "errors": len(rows) - len(successful),
        "error_rate": (len(rows) - len(successful)) / len(rows),
        "actual_idle_p50_seconds": percentile(values("actual_idle_seconds"), 0.5),
        "schedule_lag_p95_seconds": percentile(
            values("replay_schedule_lag_seconds"), 0.95
        ),
        "replay_ttft_p50_seconds": percentile(values("replay_ttft_seconds"), 0.5),
        "replay_ttft_p95_seconds": percentile(values("replay_ttft_seconds"), 0.95),
        "user_visible_resume_median_seconds": (
            statistics.median(user_visible) if user_visible else None
        ),
        "user_visible_resume_p95_seconds": percentile(user_visible, 0.95),
        "prefetch_to_completion_median_seconds": percentile(
            values("prefetch_to_completion_seconds"), 0.5
        ),
    }


def build_report(output_dir: Path) -> dict[str, Any]:
    config = load_kv_screening_config()
    study = json.loads((output_dir / "kv-screening-study.json").read_text())
    metric_summary = json.loads(
        (output_dir / "metrics/metric-summary.json").read_text()
    )
    rows = study["resumptions"]
    by_policy = {
        policy: summarize([row for row in rows if row["policy"] == policy])
        for policy in POLICIES
    }
    by_idle_and_policy = {
        str(bucket): {
            policy: summarize(
                [
                    row
                    for row in rows
                    if row["idle_bucket_seconds"] == bucket and row["policy"] == policy
                ]
            )
            for policy in POLICIES
        }
        for bucket in config["idle_bucket_seconds"]
    }
    store_bytes = metric_maximum(metric_summary, "vllm:kv_offload_store_bytes_total")
    load_bytes = metric_maximum(metric_summary, "vllm:kv_offload_load_bytes_total")
    allocation_failure_maximum = metric_maximum(
        metric_summary, "vllm:kv_offload_allocation_failure_total"
    )
    allocation_failures = allocation_failure_maximum or 0.0
    external_hits = metric_maximum(
        metric_summary, "vllm:external_prefix_cache_hits_total"
    )
    external_queries = metric_maximum(
        metric_summary, "vllm:external_prefix_cache_queries_total"
    )
    no_prefetch = by_policy["no-prefetch"]["user_visible_resume_median_seconds"]
    prefetch_medians = {
        policy: by_policy[policy]["user_visible_resume_median_seconds"]
        for policy in POLICIES[1:]
    }
    best_policy = min(
        by_policy,
        key=lambda policy: by_policy[policy]["user_visible_resume_median_seconds"],
    )
    stop_reasons = []
    expected_per_policy = (
        config["sessions_per_idle_bucket"]
        * len(config["idle_bucket_seconds"])
        // len(POLICIES)
    )
    if any(
        summary["requests"] != expected_per_policy for summary in by_policy.values()
    ):
        stop_reasons.append("unbalanced-sample-count")
    if any(
        summary["error_rate"] > config["gates"]["maximum_error_rate"]
        for summary in by_policy.values()
    ):
        stop_reasons.append("request-errors")
    if any(
        summary["schedule_lag_p95_seconds"]
        > config["gates"]["maximum_p95_schedule_lag_seconds"]
        for summary in by_policy.values()
    ):
        stop_reasons.append("client-schedule-lag")
    if not store_bytes or not load_bytes:
        stop_reasons.append("connector-activity-missing")
    if allocation_failures:
        stop_reasons.append("offload-allocation-failure")
    if config["gates"]["require_prefetch_user_latency_improvement"] and not any(
        value < no_prefetch for value in prefetch_medians.values()
    ):
        stop_reasons.append("no-prefetch-policy-improved-user-latency")
    report = {
        "schema_version": 1,
        "model": study["model"],
        "gpu": study["gpu"],
        "elapsed_seconds": study["elapsed_seconds"],
        "measured_resumptions": len(rows),
        "by_policy": by_policy,
        "by_idle_bucket_and_policy": by_idle_and_policy,
        "actual_idle_by_bucket": {
            str(bucket): {
                "minimum_seconds": min(
                    row["actual_idle_seconds"]
                    for row in rows
                    if row["idle_bucket_seconds"] == bucket
                ),
                "median_seconds": statistics.median(
                    row["actual_idle_seconds"]
                    for row in rows
                    if row["idle_bucket_seconds"] == bucket
                ),
                "maximum_seconds": max(
                    row["actual_idle_seconds"]
                    for row in rows
                    if row["idle_bucket_seconds"] == bucket
                ),
            }
            for bucket in config["idle_bucket_seconds"]
        },
        "best_user_latency_policy": best_policy,
        "prefetch_user_latency_change_fraction": {
            policy: value / no_prefetch - 1
            for policy, value in prefetch_medians.items()
        },
        "connector_store_bytes_observed_total": store_bytes,
        "connector_load_bytes_observed_total": load_bytes,
        "external_prefix_cache_hits_observed": external_hits,
        "external_prefix_cache_queries_observed": external_queries,
        "external_prefix_cache_hit_ratio": (
            external_hits / external_queries
            if external_hits is not None and external_queries
            else None
        ),
        "cpu_offload_reuse_observed": bool(load_bytes),
        "prefetch_mechanism_interpretation": (
            "CPU KV promotion was observed"
            if load_bytes
            else "no CPU KV hit/load was observed; prefetch latency benefit reflects "
            "moving recomputation before the scheduled user request"
        ),
        "offload_allocation_failure_counter_emitted": (
            allocation_failure_maximum is not None
        ),
        "offload_allocation_failures_observed": allocation_failures,
        "cpu_offload_cache_usage_maximum": metric_maximum(
            metric_summary, "vllm:kv_offload_cpu_cache_usage_perc"
        ),
        "gpu_utilization_mean_percent": metric_summary["gpu"][
            "utilization_gpu_percent"
        ]["mean"],
        "gpu_utilization_maximum_percent": metric_summary["gpu"][
            "utilization_gpu_percent"
        ]["maximum"],
        "metric_sample_count": metric_summary["sample_count"],
        "metric_samples_with_errors": metric_summary["samples_with_errors"],
        "stop_reasons": stop_reasons,
        "gate_passed": not stop_reasons,
        "interpretation_limits": [
            "30 resumptions per policy are a screening sample, not a production SLO sample",
            "idle buckets are minimum idle durations; actual idle time is recorded per session",
            "the two minimum-idle phases produced overlapping actual-idle distributions",
            "all policies share one randomized offload-enabled container",
        ],
        "credentials_recorded": False,
        "prompt_or_response_text_recorded": False,
    }
    (output_dir / "kv-screening-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build_report(args.output_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
