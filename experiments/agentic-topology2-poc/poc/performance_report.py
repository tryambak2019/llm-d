"""Combine lifecycle, request, vLLM, and GPU evidence into one report."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path
from typing import Any

from .performance_study import percentile


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def mean_confidence_interval(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    mean = statistics.fmean(values)
    if len(values) == 1:
        return {"mean": mean, "lower_95": mean, "upper_95": mean}
    # Predeclared study size is ten pairs; t(9, .975) = 2.262.
    critical = 2.262 if len(values) == 10 else 1.96
    margin = critical * statistics.stdev(values) / math.sqrt(len(values))
    return {"mean": mean, "lower_95": mean - margin, "upper_95": mean + margin}


def lifecycle_summary(comparison: dict[str, Any]) -> dict[str, Any]:
    repetitions: dict[int, dict[str, dict[str, Any]]] = {}
    for trial in comparison["trials"]:
        repetitions.setdefault(int(trial["repetition"]), {})[trial["arm"]] = trial
    pairs = []
    for repetition, arms in sorted(repetitions.items()):
        if set(arms) != {"always-on", "wake-on-stateful-tool"}:
            continue
        selective = arms["wake-on-stateful-tool"]
        baseline = arms["always-on"]
        pairs.append(
            {
                "repetition": repetition,
                "actor_worker_seconds_saved": baseline["actor_worker_seconds"]
                - selective["actor_worker_seconds"],
                "application_latency_seconds_added": selective[
                    "application_latency_seconds"
                ]
                - baseline["application_latency_seconds"],
                "valid": selective["valid"] and baseline["valid"],
            }
        )
    worker_differences = [pair["actor_worker_seconds_saved"] for pair in pairs]
    latency_differences = [pair["application_latency_seconds_added"] for pair in pairs]
    return {
        "pair_count": len(pairs),
        "all_pairs_valid": all(pair["valid"] for pair in pairs),
        "pairs": pairs,
        "actor_worker_seconds_saved": mean_confidence_interval(worker_differences),
        "application_latency_seconds_added": mean_confidence_interval(
            latency_differences
        ),
    }


def phase_windows(requests: list[dict[str, Any]]) -> dict[str, tuple[float, float]]:
    windows = {}
    for phase in {request["phase"] for request in requests}:
        selected = [request for request in requests if request["phase"] == phase]
        windows[phase] = (
            min(float(request["started_epoch"]) for request in selected),
            max(float(request["completed_epoch"]) for request in selected),
        )
    return windows


def metric_values(
    samples: list[dict[str, Any]], metric_name: str, operation: str
) -> float | None:
    values = [
        float(value)
        for sample in samples
        for name, value in sample["metrics"].items()
        if name.split("{", 1)[0] == metric_name
    ]
    if not values:
        return None
    if operation == "maximum":
        return max(values)
    if operation == "mean":
        return statistics.fmean(values)
    if operation == "delta":
        return max(values) - min(values)
    raise ValueError(operation)


def phase_metrics(
    requests: list[dict[str, Any]],
    vllm_samples: list[dict[str, Any]],
    gpu_samples: list[dict[str, Any]],
) -> dict[str, Any]:
    evidence = {}
    for phase, (started, completed) in phase_windows(requests).items():
        selected_vllm = [
            sample
            for sample in vllm_samples
            if started <= sample["wall_time"] <= completed
        ]
        selected_gpu = [
            sample
            for sample in gpu_samples
            if started <= sample["wall_time"] <= completed
        ]
        phase_requests = [request for request in requests if request["phase"] == phase]
        evidence[phase] = {
            "request_count": len(phase_requests),
            "error_count": sum(
                request["error_type"] is not None for request in phase_requests
            ),
            "ttft_p95_seconds": percentile(
                [
                    request["ttft_seconds"]
                    for request in phase_requests
                    if request["ttft_seconds"] is not None
                ],
                0.95,
            ),
            "gpu_utilization_mean_percent": metric_values(
                selected_gpu, "utilization_gpu_percent", "mean"
            ),
            "gpu_utilization_maximum_percent": metric_values(
                selected_gpu, "utilization_gpu_percent", "maximum"
            ),
            "gpu_memory_maximum_mib": metric_values(
                selected_gpu, "memory_used_mib", "maximum"
            ),
            "kv_cache_usage_maximum": metric_values(
                selected_vllm, "vllm:kv_cache_usage_perc", "maximum"
            ),
            "requests_running_maximum": metric_values(
                selected_vllm, "vllm:num_requests_running", "maximum"
            ),
            "requests_waiting_maximum": metric_values(
                selected_vllm, "vllm:num_requests_waiting", "maximum"
            ),
            "prefix_cache_queries_delta": metric_values(
                selected_vllm, "vllm:prefix_cache_queries_total", "delta"
            ),
            "prefix_cache_hits_delta": metric_values(
                selected_vllm, "vllm:prefix_cache_hits_total", "delta"
            ),
        }
    return evidence


def capacity_summary(performance: dict[str, Any]) -> dict[str, Any]:
    by_context: dict[int, list[dict[str, Any]]] = {}
    for decision in performance["capacity_decisions"]:
        by_context.setdefault(int(decision["context_token_target"]), []).append(
            decision
        )
    result = {}
    for context, decisions in sorted(by_context.items()):
        passing = [decision for decision in decisions if not decision["stop_reasons"]]
        result[str(context)] = {
            "maximum_passing_concurrency": max(
                (decision["concurrency"] for decision in passing), default=0
            ),
            "tested": decisions,
        }
    return result


def build_report(output_dir: Path) -> dict[str, Any]:
    comparison = json.loads((output_dir / "comparison.json").read_text())
    performance = json.loads((output_dir / "performance-full.json").read_text())
    requests = load_jsonl(output_dir / "request-results.jsonl")
    vllm_samples = load_jsonl(output_dir / "metrics" / "vllm-timeseries.jsonl")
    gpu_samples = load_jsonl(output_dir / "metrics" / "gpu-timeseries.jsonl")
    report = {
        "schema_version": 1,
        "scope": "paired Topology 2 lifecycle plus L4 KV, GPU, and capacity study",
        "lifecycle": lifecycle_summary(comparison),
        "capacity": capacity_summary(performance),
        "phases": phase_metrics(requests, vllm_samples, gpu_samples),
        "credentials_recorded": False,
        "response_text_recorded": False,
    }
    (output_dir / "performance-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build_report(args.output_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
