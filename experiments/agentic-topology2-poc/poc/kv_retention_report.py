"""Evaluate one isolated CPU-tier retention point from request-aligned metrics."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

from .kv_offload_report import metric_maximum
from .kv_retention_config import load_kv_retention_config


def _family_value(sample: dict[str, Any], family: str) -> float | None:
    values = [
        float(value)
        for name, value in sample.get("metrics", {}).items()
        if name == family or name.startswith(f"{family}{{")
    ]
    return sum(values) if values else None


def _counter_delta(
    samples: list[dict[str, Any]], family: str, start: float, end: float
) -> float | None:
    before = [sample for sample in samples if sample["wall_time"] <= start]
    after = [sample for sample in samples if sample["wall_time"] >= end]
    if not before or not after:
        return None
    first = _family_value(before[-1], family)
    last = _family_value(after[0], family)
    if first is None and last is None:
        return None
    return max(0.0, (last or 0.0) - (first or 0.0))


def _load_timeseries(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _window_deltas(
    samples: list[dict[str, Any]], row: dict[str, Any], settle_seconds: float
) -> dict[str, float | None]:
    end = row["completed_epoch"] + min(0.5, settle_seconds / 2)
    return {
        "load_bytes": _counter_delta(
            samples,
            "vllm:kv_offload_load_bytes_total",
            row["started_epoch"],
            end,
        ),
        "external_hits": _counter_delta(
            samples,
            "vllm:external_prefix_cache_hits_total",
            row["started_epoch"],
            end,
        ),
    }


def _classify_replay(
    row: dict[str, Any], block_tokens: int, bytes_per_token: int
) -> dict[str, Any]:
    prompt_tokens = (row.get("usage") or {}).get("prompt_tokens")
    observed_load_bytes = row["metric_deltas"]["load_bytes"] or 0.0
    observed_external_hits = row["metric_deltas"]["external_hits"] or 0.0
    if not isinstance(prompt_tokens, int) or prompt_tokens <= block_tokens:
        return {
            "expected_complete_external_hits": None,
            "expected_complete_load_bytes": None,
            "external_hit_retention_fraction": None,
            "load_byte_retention_fraction": None,
            "complete_external_hit_retention": False,
            "complete_load_byte_retention": False,
            "retention_status": "unmeasurable",
        }

    # vLLM looks up only complete prefix-cache blocks before the final prompt
    # token. A partial final block is computed, not externally loaded.
    expected_external_hits = ((prompt_tokens - 1) // block_tokens) * block_tokens
    expected_load_bytes = expected_external_hits * bytes_per_token
    complete_external_hits = observed_external_hits >= expected_external_hits
    complete_load_bytes = observed_load_bytes >= expected_load_bytes
    if complete_external_hits and complete_load_bytes:
        status = "complete"
    elif observed_external_hits > 0 or observed_load_bytes > 0:
        status = "partial"
    else:
        status = "miss"
    return {
        "expected_complete_external_hits": expected_external_hits,
        "expected_complete_load_bytes": expected_load_bytes,
        "external_hit_retention_fraction": min(
            observed_external_hits / expected_external_hits, 1.0
        ),
        "load_byte_retention_fraction": min(
            observed_load_bytes / expected_load_bytes, 1.0
        ),
        "complete_external_hit_retention": complete_external_hits,
        "complete_load_byte_retention": complete_load_bytes,
        "retention_status": status,
    }


def build_point_report(output_dir: Path) -> dict[str, Any]:
    config = load_kv_retention_config()
    study = json.loads((output_dir / "kv-retention-study.json").read_text())
    metric_summary = json.loads(
        (output_dir / "metrics/metric-summary.json").read_text()
    )
    samples = _load_timeseries(output_dir / "metrics/vllm-timeseries.jsonl")
    control_deltas = _window_deltas(samples, study["control"], config["settle_seconds"])
    replay_rows = []
    for row in study["replays"]:
        replay = row | {
            "metric_deltas": _window_deltas(samples, row, config["settle_seconds"])
        }
        replay_rows.append(
            replay
            | _classify_replay(
                replay, config["kv_block_tokens"], config["kv_bytes_per_token"]
            )
        )
    load_bytes = metric_maximum(metric_summary, "vllm:kv_offload_load_bytes_total")
    store_bytes = metric_maximum(metric_summary, "vllm:kv_offload_store_bytes_total")
    external_hits = metric_maximum(
        metric_summary, "vllm:external_prefix_cache_hits_total"
    )
    allocation_failure_maximum = metric_maximum(
        metric_summary, "vllm:kv_offload_allocation_failure_total"
    )
    allocation_failures = allocation_failure_maximum or 0.0
    replay_load_hits = sum(
        bool((row["metric_deltas"]["load_bytes"] or 0) > 0) for row in replay_rows
    )
    replay_external_hits = sum(
        bool((row["metric_deltas"]["external_hits"] or 0) > 0) for row in replay_rows
    )
    replay_complete_loads = sum(
        row["complete_load_byte_retention"] for row in replay_rows
    )
    replay_complete_hits = sum(
        row["complete_external_hit_retention"] for row in replay_rows
    )
    replay_complete = sum(row["retention_status"] == "complete" for row in replay_rows)
    replay_partial = sum(row["retention_status"] == "partial" for row in replay_rows)
    replay_misses = sum(row["retention_status"] == "miss" for row in replay_rows)
    replay_unmeasurable = sum(
        row["retention_status"] == "unmeasurable" for row in replay_rows
    )
    negative_control_miss = (
        not control_deltas["load_bytes"] and not control_deltas["external_hits"]
    )
    target = config["session_context_tokens"]
    tolerance = config["maximum_prompt_token_error_fraction"]
    observed_prompt_tokens = (
        study["seed_prompt_tokens"] + study["pressure_prompt_tokens"]
    )
    prompt_contract_passed = all(
        target * (1 - tolerance) <= tokens <= target * (1 + tolerance)
        for tokens in observed_prompt_tokens
    )
    errors = sum(bool(row["error_type"]) for row in study["replays"])
    stop_reasons = []
    if errors / len(replay_rows) > config["gates"]["maximum_error_rate"]:
        stop_reasons.append("request-errors")
    if not prompt_contract_passed:
        stop_reasons.append("prompt-token-contract")
    if config["gates"]["require_negative_control_miss"] and not negative_control_miss:
        stop_reasons.append("negative-control-unexpected-hit")
    if config["gates"]["require_store_bytes"] and not store_bytes:
        stop_reasons.append("store-bytes-missing")
    all_replays_completely_loaded = replay_complete_loads == len(replay_rows)
    all_replays_completely_hit = replay_complete_hits == len(replay_rows)
    if config["gates"]["require_load_bytes"] and not all_replays_completely_loaded:
        stop_reasons.append("replay-complete-load-bytes-missing")
    if config["gates"]["require_external_hit"] and not all_replays_completely_hit:
        stop_reasons.append("replay-complete-external-hit-missing")
    if config["gates"][
        "require_all_seeded_replays_retained"
    ] and replay_complete != len(replay_rows):
        stop_reasons.append("seeded-replay-incomplete-retention")
    if replay_unmeasurable:
        stop_reasons.append("replay-prompt-tokens-missing")
    if allocation_failures > config["gates"]["maximum_allocation_failures"]:
        stop_reasons.append("offload-allocation-failure")
    report = {
        "schema_version": 2,
        "model": study["model"],
        "gpu": study["gpu"],
        "session_count": study["session_count"],
        "elapsed_seconds": study["elapsed_seconds"],
        "replay_requests": len(replay_rows),
        "replay_errors": errors,
        "prompt_token_minimum": min(observed_prompt_tokens),
        "prompt_token_maximum": max(observed_prompt_tokens),
        "prompt_token_contract_passed": prompt_contract_passed,
        "replay_ttft_median_seconds": statistics.median(
            row["ttft_seconds"] for row in replay_rows
        ),
        "replay_latency_median_seconds": statistics.median(
            row["latency_seconds"] for row in replay_rows
        ),
        "negative_control_metric_deltas": control_deltas,
        "negative_control_miss": negative_control_miss,
        "replay_requests_with_load_bytes": replay_load_hits,
        "replay_requests_with_external_hits": replay_external_hits,
        "replay_load_fraction": replay_load_hits / len(replay_rows),
        "replay_external_hit_fraction": replay_external_hits / len(replay_rows),
        "replay_requests_fully_retained": replay_complete,
        "replay_requests_partially_retained": replay_partial,
        "replay_requests_missed": replay_misses,
        "replay_requests_unmeasurable": replay_unmeasurable,
        "replay_complete_retention_fraction": replay_complete / len(replay_rows),
        "replays": replay_rows,
        "connector_store_bytes_observed_total": store_bytes,
        "connector_load_bytes_observed_total": load_bytes,
        "external_prefix_cache_hits_observed": external_hits,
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
        "metric_sample_count": metric_summary["sample_count"],
        "metric_samples_with_errors": metric_summary["samples_with_errors"],
        "retention_point_passed": not stop_reasons,
        "stop_reasons": stop_reasons,
        "interpretation_limits": [
            "one lifecycle is a boundary screen, not repeatability evidence",
            "counter attribution uses request timestamps and one-second metric samples",
            "complete retention requires expected full-block hits and load bytes",
            "the boundary and preceding passing point require independent confirmation",
        ],
        "credentials_recorded": False,
        "prompt_or_response_text_recorded": False,
    }
    (output_dir / "kv-retention-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build_point_report(args.output_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
