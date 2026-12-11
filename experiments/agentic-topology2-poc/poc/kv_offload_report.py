"""Build a conservative comparison from two KV arm evidence directories."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


def metric_delta(summary: dict[str, Any], prefix: str) -> float | None:
    matches = [
        value
        for name, value in summary.get("vllm", {}).items()
        if name.startswith(prefix) and value is not None
    ]
    if not matches:
        return None
    return sum(value["maximum"] - value["minimum"] for value in matches)


def metric_maximum(summary: dict[str, Any], prefix: str) -> float | None:
    matches = [
        value["maximum"]
        for name, value in summary.get("vllm", {}).items()
        if name.startswith(prefix) and value is not None
    ]
    return max(matches) if matches else None


def median(rows: list[dict[str, Any]], field: str) -> float:
    return statistics.median(float(row[field]) for row in rows)


def gpu_mean(summary: dict[str, Any], name: str) -> float | None:
    values = summary.get("gpu", {}).get(name)
    return values.get("mean") if values else None


def build_report(baseline_dir: Path, offload_dir: Path) -> dict[str, Any]:
    baseline = json.loads((baseline_dir / "kv-arm-summary.json").read_text())
    offload = json.loads((offload_dir / "kv-arm-summary.json").read_text())
    baseline_metrics = json.loads(
        (baseline_dir / "metrics/metric-summary.json").read_text()
    )
    offload_metrics = json.loads(
        (offload_dir / "metrics/metric-summary.json").read_text()
    )
    base_rows = baseline["repetitions"]
    offload_rows = offload["repetitions"]
    base_ttft = median(base_rows, "replay_ttft_seconds")
    offload_ttft = median(offload_rows, "replay_ttft_seconds")
    store_bytes = metric_maximum(offload_metrics, "vllm:kv_offload_store_bytes_total")
    load_bytes = metric_maximum(offload_metrics, "vllm:kv_offload_load_bytes_total")
    store_growth = metric_delta(offload_metrics, "vllm:kv_offload_store_bytes_total")
    load_growth = metric_delta(offload_metrics, "vllm:kv_offload_load_bytes_total")
    allocation_failure_maximum = metric_maximum(
        offload_metrics, "vllm:kv_offload_allocation_failure_total"
    )
    # vLLM 0.31 creates this counter series only when prepare_store returns
    # None and increase_counter() is called. An absent series therefore means
    # zero observed allocation failures, rather than missing instrumentation.
    allocation_failures = allocation_failure_maximum or 0.0
    external_hits = metric_maximum(
        offload_metrics, "vllm:external_prefix_cache_hits_total"
    )
    external_queries = metric_maximum(
        offload_metrics, "vllm:external_prefix_cache_queries_total"
    )
    cpu_cache_usage = metric_maximum(
        offload_metrics, "vllm:kv_offload_cpu_cache_usage_perc"
    )
    load_time = metric_maximum(offload_metrics, "vllm:kv_offload_load_time_total")
    connector_observed = bool(store_bytes and load_bytes)
    report = {
        "schema_version": 1,
        "sample_count_per_arm": len(base_rows),
        "baseline_replay_ttft_median_seconds": base_ttft,
        "offload_prefetched_replay_ttft_median_seconds": offload_ttft,
        "replay_ttft_change_fraction": (offload_ttft / base_ttft) - 1,
        "baseline_resume_wall_median_seconds": median(base_rows, "resume_wall_seconds"),
        "offload_total_resume_wall_median_seconds": median(
            offload_rows, "resume_wall_seconds"
        ),
        "offload_store_bytes_observed_total": store_bytes,
        "offload_load_bytes_observed_total": load_bytes,
        "offload_store_bytes_sampled_growth": store_growth,
        "offload_load_bytes_sampled_growth": load_growth,
        "offload_load_time_observed_total_seconds": load_time,
        "external_prefix_cache_hits_observed": external_hits,
        "external_prefix_cache_queries_observed": external_queries,
        "external_prefix_cache_hit_ratio": (
            external_hits / external_queries
            if external_hits is not None and external_queries
            else None
        ),
        "cpu_offload_cache_usage_maximum": cpu_cache_usage,
        "baseline_gpu_utilization_mean_percent": gpu_mean(
            baseline_metrics, "utilization_gpu_percent"
        ),
        "offload_gpu_utilization_mean_percent": gpu_mean(
            offload_metrics, "utilization_gpu_percent"
        ),
        "offload_allocation_failure_counter_emitted": (
            allocation_failure_maximum is not None
        ),
        "offload_allocation_failures_observed": allocation_failures,
        "offload_allocation_failure_semantics": (
            "vLLM 0.31 emits the series only after prepare_store returns None; "
            "absence means zero observed failures"
        ),
        "connector_store_and_load_observed": connector_observed,
        "prefetched_replay_improved": offload_ttft < base_ttft,
        "gate_passed": connector_observed
        and allocation_failures == 0
        and offload_ttft < base_ttft,
        "interpretation_limits": [
            "prefetch latency is included in offload_total_resume_wall_median_seconds",
            "three repetitions are directional and not a production SLO sample",
            "automatic content-addressed offload is not an API for session-directed demotion",
        ],
        "credentials_recorded": False,
        "prompt_or_response_text_recorded": False,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--offload-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build_report(args.baseline_dir, args.offload_dir)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
