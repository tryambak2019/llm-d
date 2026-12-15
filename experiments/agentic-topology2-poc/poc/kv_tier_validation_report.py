"""Evaluate one 24 GiB, four-session retention lifecycle."""

from __future__ import annotations

import argparse
import itertools
import json
import statistics
from pathlib import Path
from typing import Any

from .kv_tier_validation_config import load_kv_tier_validation_config


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _family_value(sample: dict[str, Any], family: str) -> float | None:
    values = [
        float(value)
        for name, value in sample.get("metrics", {}).items()
        if name == family or name.startswith(f"{family}{{")
    ]
    return sum(values) if values else None


def _counter_window(
    samples: list[dict[str, Any]],
    family: str,
    start: float,
    end: float,
    maximum_gap: float,
    *,
    missing_as_zero: bool = False,
) -> dict[str, Any]:
    before = [sample for sample in samples if sample["wall_time"] <= start]
    after = [sample for sample in samples if sample["wall_time"] >= end]
    if not before or not after:
        return {"delta": None, "valid": False, "reason": "missing-bracket"}
    first = before[-1]
    last = after[0]
    first_value = _family_value(first, family)
    last_value = _family_value(last, family)
    if not missing_as_zero and (first_value is None or last_value is None):
        return {"delta": None, "valid": False, "reason": "metric-family-missing"}
    if first.get("errors") or last.get("errors"):
        return {"delta": None, "valid": False, "reason": "bracket-sample-error"}
    if (
        start - first["wall_time"] > maximum_gap
        or last["wall_time"] - end > maximum_gap
    ):
        return {"delta": None, "valid": False, "reason": "bracket-gap"}
    first_emitted = first_value is not None
    last_emitted = last_value is not None
    first_value = first_value if first_emitted else 0.0
    last_value = last_value if last_emitted else 0.0
    if last_value < first_value:
        return {"delta": None, "valid": False, "reason": "counter-reset"}
    return {
        "delta": last_value - first_value,
        "valid": True,
        "reason": None,
        "before_wall_time": first["wall_time"],
        "after_wall_time": last["wall_time"],
        "before_value": first_value,
        "after_value": last_value,
        "before_series_emitted": first_emitted,
        "after_series_emitted": last_emitted,
        "missing_series_semantics": "zero-until-first-observation"
        if missing_as_zero and not (first_emitted and last_emitted)
        else None,
    }


def _request_window(
    samples: list[dict[str, Any]],
    row: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    end = row["completed_epoch"] + min(0.5, config["settle_seconds"] / 2)
    families = {
        "load_bytes": "vllm:kv_offload_load_bytes_total",
        "load_time_seconds": "vllm:kv_offload_load_time_total",
        "external_hits": "vllm:external_prefix_cache_hits_total",
    }
    return {
        name: _counter_window(
            samples,
            family,
            row["started_epoch"],
            end,
            config["maximum_metric_gap_seconds"],
            missing_as_zero=name in {"load_bytes", "load_time_seconds"},
        )
        for name, family in families.items()
    }


def _expected_replay(prompt_tokens: int, config: dict[str, Any]) -> tuple[int, int]:
    block_tokens = config["kv_block_tokens"]
    hit_tokens = ((prompt_tokens - 1) // block_tokens) * block_tokens
    return hit_tokens, hit_tokens * config["kv_bytes_per_token"]


def _expected_store_bytes(rows: list[dict[str, Any]], config: dict[str, Any]) -> int:
    blocks = sum(
        row["usage"]["prompt_tokens"] // config["kv_block_tokens"] for row in rows
    )
    return blocks * config["kv_block_tokens"] * config["kv_bytes_per_token"]


def _maximum_gap(
    samples: list[dict[str, Any]], start: float, end: float
) -> float | None:
    selected = [
        sample["wall_time"] for sample in samples if start <= sample["wall_time"] <= end
    ]
    if len(selected) < 2:
        return None
    return max(later - earlier for earlier, later in itertools.pairwise(selected))


def _summary_maximum(summary: dict[str, Any], section: str, name: str) -> float | None:
    row = (summary.get(section) or {}).get(name)
    return None if not row else row.get("maximum")


def _modal_app_identity(path: Path, app_name: str) -> dict[str, Any] | None:
    rows = json.loads(path.read_text())
    if not isinstance(rows, list):
        return None
    matches = [
        row
        for row in rows
        if isinstance(row, dict) and app_name in {str(value) for value in row.values()}
    ]
    active = [
        row
        for row in matches
        if str(
            next(
                (
                    value
                    for key, value in row.items()
                    if key.lower().replace("_", " ") == "state"
                ),
                "",
            )
        ).lower()
        not in {"stopped", "completed"}
    ]
    if len(active) == 1:
        matches = active
    if len(matches) != 1:
        return None
    row = matches[0]
    app_id = next(
        (
            value
            for key, value in row.items()
            if key.lower().replace("_", " ") in {"app id", "id"}
            and isinstance(value, str)
            and value.startswith("ap-")
        ),
        None,
    )
    return {"app_id": app_id, "state": row} if app_id else None


def build_report(output_dir: Path) -> dict[str, Any]:
    config = load_kv_tier_validation_config()
    gpu_window = json.loads((output_dir / "gpu-window.json").read_text())
    study = json.loads((output_dir / "kv-retention-study.json").read_text())
    requests = _load_jsonl(output_dir / "retention-request-results.jsonl")
    samples = _load_jsonl(output_dir / "metrics/vllm-timeseries.jsonl")
    metric_summary = json.loads(
        (output_dir / "metrics/metric-summary.json").read_text()
    )
    modal_app = _modal_app_identity(
        output_dir / "modal-app-state-before.json", "llmd-agentic-topology1"
    )
    expected_order = config["replay_orders"][study["lifecycle_index"] - 1]
    pre_replay = [row for row in requests if row["phase"] != "replay"]
    expected_store_bytes = _expected_store_bytes(pre_replay, config)
    store_window = {
        "bytes": _counter_window(
            samples,
            "vllm:kv_offload_store_bytes_total",
            study["baseline_epoch"],
            study["pre_replay_epoch"],
            config["maximum_metric_gap_seconds"],
            missing_as_zero=True,
        ),
        "time_seconds": _counter_window(
            samples,
            "vllm:kv_offload_store_time_total",
            study["baseline_epoch"],
            study["pre_replay_epoch"],
            config["maximum_metric_gap_seconds"],
            missing_as_zero=True,
        ),
    }
    control_windows = _request_window(samples, study["control"], config)
    replay_rows = []
    for row in study["replays"]:
        prompt_tokens = row["usage"]["prompt_tokens"]
        expected_hits, expected_load_bytes = _expected_replay(prompt_tokens, config)
        windows = _request_window(samples, row, config)
        exact_hits = (
            windows["external_hits"]["valid"]
            and windows["external_hits"]["delta"] == expected_hits
        )
        exact_load = (
            windows["load_bytes"]["valid"]
            and windows["load_bytes"]["delta"] == expected_load_bytes
        )
        load_time_recorded = (
            windows["load_time_seconds"]["valid"]
            and windows["load_time_seconds"]["delta"] is not None
            and windows["load_time_seconds"]["delta"] > 0
        )
        replay_rows.append(
            row
            | {
                "expected_external_hits": expected_hits,
                "expected_load_bytes": expected_load_bytes,
                "metric_windows": windows,
                "exact_external_hits": exact_hits,
                "exact_load_bytes": exact_load,
                "load_time_recorded": load_time_recorded,
                "retention_status": "complete"
                if exact_hits and exact_load and load_time_recorded
                else "unmeasurable"
                if not all(window["valid"] for window in windows.values())
                else "incomplete",
            }
        )

    target = config["session_context_tokens"]
    tolerance = config["maximum_prompt_token_error_fraction"]
    prompt_contract_passed = all(
        row.get("usage")
        and target * (1 - tolerance)
        <= row["usage"]["prompt_tokens"]
        <= target * (1 + tolerance)
        for row in requests
    )
    request_ids = [row["request_id"] for row in requests]
    expected_requests = config["gates"]["expected_requests_per_lifecycle"]
    requests_reconciled = (
        len(requests) == expected_requests
        and len(set(request_ids)) == expected_requests
        and sum(row["phase"] == "seed" for row in requests) == 4
        and sum(row["phase"] == "pressure" for row in requests) == 20
        and sum(row["phase"] == "unseeded-control" for row in requests) == 1
        and sum(row["phase"] == "replay" for row in requests) == 4
    )
    request_errors = sum(bool(row.get("error_type")) for row in requests)
    final_end = max(row["completed_epoch"] for row in requests) + 0.5
    maximum_gap = _maximum_gap(samples, study["baseline_epoch"], final_end)
    telemetry_contiguous = (
        maximum_gap is not None and maximum_gap <= config["maximum_metric_gap_seconds"]
    )
    allocation_window = _counter_window(
        samples,
        "vllm:kv_offload_allocation_failure_total",
        study["baseline_epoch"],
        final_end,
        config["maximum_metric_gap_seconds"],
        missing_as_zero=True,
    )
    allocation_failures = allocation_window["delta"]
    memory_maximum = _summary_maximum(
        metric_summary, "memory", "cgroup_memory_max_bytes"
    )
    memory_minimum = (
        (metric_summary.get("memory") or {}).get("cgroup_memory_max_bytes") or {}
    ).get("minimum")
    memory_peak = _summary_maximum(metric_summary, "memory", "cgroup_memory_peak_bytes")
    process_tree_rss_peak = _summary_maximum(
        metric_summary, "memory", "process_tree_rss_bytes"
    )
    hard_memory_limit_attested = (
        memory_minimum == memory_maximum == config["modal_memory_bytes"]
    )
    ready_events = metric_summary.get("endpoint_ready_events") or []
    ready_contract = bool(ready_events) and all(
        event.get("image") == config["runtime_image"]
        and event.get("model") == config["model"]
        and event.get("model_revision") == config["model_revision"]
        and event.get("gpu") == config["gpu"]
        and event.get("kv_offload_bytes") == config["cpu_offload_bytes"]
        and event.get("modal_memory_bytes") == config["modal_memory_bytes"]
        and (event.get("runtime_versions") or {}).get("vllm") == config["vllm_version"]
        and event.get("metrics_sample_seconds") == config["metrics_sample_seconds"]
        for event in ready_events
    )
    gpu_upper_bound_seconds = gpu_window["upper_bound_seconds"]
    gpu_cost_usd = gpu_upper_bound_seconds * config["cost"]["l4_usd_per_second"]
    memory_cost_usd = (
        gpu_upper_bound_seconds
        * (config["modal_memory_bytes"] / 1024**3)
        * config["cost"]["memory_usd_per_gib_second"]
    )
    cpu_cost_usd = (
        gpu_upper_bound_seconds
        * config["modal_cpu_request_cores"]
        * config["cost"]["cpu_usd_per_core_second"]
    )
    total_modal_cost_usd = gpu_cost_usd + memory_cost_usd + cpu_cost_usd
    negative_control_miss = all(
        control_windows[name]["valid"] and control_windows[name]["delta"] == 0
        for name in ("load_bytes", "external_hits")
    )
    evidence_windows_valid = (
        all(window["valid"] for window in store_window.values())
        and all(window["valid"] for window in control_windows.values())
        and all(
            window["valid"]
            for row in replay_rows
            for window in row["metric_windows"].values()
        )
    )
    offload_counter_pipeline_emitted = (
        store_window["bytes"].get("after_series_emitted") is True
        and store_window["time_seconds"].get("after_series_emitted") is True
        and all(
            row["metric_windows"][name].get("after_series_emitted") is True
            for row in replay_rows
            for name in ("load_bytes", "load_time_seconds")
        )
    )
    validity_checks = {
        "runtime-contract": ready_contract,
        "modal-app-identity": modal_app is not None,
        "replay-order": study["replay_order"] == expected_order,
        "request-reconciliation": requests_reconciled,
        "request-errors": request_errors == 0,
        "prompt-token-contract": prompt_contract_passed,
        "evidence-windows": evidence_windows_valid,
        "allocation-counter-window": allocation_window["valid"],
        "offload-counter-pipeline": offload_counter_pipeline_emitted,
        "telemetry-contiguous": telemetry_contiguous,
        "telemetry-errors": metric_summary["samples_with_errors"] == 0,
        "hard-memory-limit": hard_memory_limit_attested,
        "single-function": len(metric_summary.get("modal_function_ids") or []) == 1,
        "single-container-task": len(metric_summary.get("modal_task_ids") or []) == 1,
        "app-stop": gpu_window.get("app_stop_status") == 0,
    }
    workload_completed_under_hard_limit = (
        hard_memory_limit_attested
        and requests_reconciled
        and request_errors == 0
        and len(metric_summary.get("modal_task_ids") or []) == 1
    )
    no_oom_termination = (
        workload_completed_under_hard_limit
        and gpu_window.get("app_stop_status") == 0
        and gpu_window.get("watchdog_triggered") is False
    )
    outcome_checks = {
        "pre-replay-store-bytes": store_window["bytes"]["valid"]
        and store_window["bytes"]["delta"] == expected_store_bytes,
        "store-time": store_window["time_seconds"]["valid"]
        and (store_window["time_seconds"]["delta"] or 0) > 0,
        "negative-control-miss": negative_control_miss,
        "complete-replays": all(
            row["retention_status"] == "complete" for row in replay_rows
        ),
        "allocation-failures": allocation_failures == 0,
        "gpu-time-cap": gpu_upper_bound_seconds
        <= config["cost"]["maximum_gpu_seconds_per_lifecycle"],
        "gpu-watchdog-not-triggered": gpu_window.get("watchdog_triggered") is False,
        "gpu-cost-cap": gpu_cost_usd <= config["cost"]["maximum_gpu_usd_per_lifecycle"],
        "total-modal-cost-cap": total_modal_cost_usd
        <= config["cost"]["maximum_modal_usd_per_lifecycle"],
        "workload-completed-under-hard-memory-limit": (
            workload_completed_under_hard_limit
        ),
        "no-oom-termination": no_oom_termination,
    }
    lifecycle_valid = all(validity_checks.values())
    lifecycle_passed = lifecycle_valid and all(outcome_checks.values())
    invalid_reasons = [name for name, passed in validity_checks.items() if not passed]
    stop_reasons = invalid_reasons + [
        name for name, passed in outcome_checks.items() if not passed
    ]
    report = {
        "schema_version": 1,
        "lifecycle_index": study["lifecycle_index"],
        "model": study["model"],
        "gpu": study["gpu"],
        "runtime_contract_passed": ready_contract,
        "replay_order": study["replay_order"],
        "expected_replay_order": expected_order,
        "request_count": len(requests),
        "expected_request_count": expected_requests,
        "requests_reconciled": requests_reconciled,
        "request_errors": request_errors,
        "prompt_token_contract_passed": prompt_contract_passed,
        "expected_pre_replay_store_bytes": expected_store_bytes,
        "pre_replay_store_windows": store_window,
        "negative_control_windows": control_windows,
        "negative_control_miss": negative_control_miss,
        "replays": replay_rows,
        "complete_replays": sum(
            row["retention_status"] == "complete" for row in replay_rows
        ),
        "replay_ttft_median_seconds": statistics.median(
            row["ttft_seconds"] for row in replay_rows
        ),
        "replay_latency_median_seconds": statistics.median(
            row["latency_seconds"] for row in replay_rows
        ),
        "maximum_metric_gap_seconds_observed": maximum_gap,
        "metric_sample_count": metric_summary["sample_count"],
        "metric_samples_with_errors": metric_summary["samples_with_errors"],
        "allocation_failure_counter_emitted": bool(
            allocation_window.get("before_series_emitted")
            or allocation_window.get("after_series_emitted")
        ),
        "allocation_failure_window": allocation_window,
        "allocation_failures_observed": allocation_failures,
        "gpu_window": gpu_window,
        "gpu_upper_bound_seconds": gpu_upper_bound_seconds,
        "estimated_gpu_cost_usd": gpu_cost_usd,
        "estimated_memory_cost_usd": memory_cost_usd,
        "estimated_cpu_cost_usd": cpu_cost_usd,
        "estimated_modal_cost_usd": total_modal_cost_usd,
        "hard_memory_limit_bytes": config["modal_memory_bytes"],
        "hard_memory_limit_attested": hard_memory_limit_attested,
        "workload_completed_under_hard_memory_limit": (
            workload_completed_under_hard_limit
        ),
        "oom_termination_observed": False if no_oom_termination else None,
        "cgroup_memory_max_bytes": memory_maximum,
        "cgroup_memory_peak_bytes": memory_peak,
        "process_tree_sampled_peak_rss_bytes": process_tree_rss_peak,
        "modal_function_ids": metric_summary.get("modal_function_ids") or [],
        "modal_task_ids": metric_summary.get("modal_task_ids") or [],
        "endpoint_ready_events": ready_events,
        "modal_app": modal_app,
        "validity_checks": validity_checks,
        "outcome_checks": outcome_checks,
        "checks": validity_checks | outcome_checks,
        "lifecycle_valid": lifecycle_valid,
        "lifecycle_passed": lifecycle_passed,
        "invalid_reasons": invalid_reasons,
        "stop_reasons": stop_reasons,
        "interpretation_limits": [
            "successful completion under the exact enforced 44 GiB request and hard limit is the memory acceptance gate",
            "cgroup memory peak and process-tree RSS are diagnostics when available and are not acceptance gates",
            "connector store/load time counters are not user-visible request latency",
            "GPU time is a conservative client wall-clock bound from the triggering request through app-stop completion",
            "Modal CPU cost is retained in provider metrics but excluded from the immediate estimate because billing data can be delayed",
            "the result applies only to the pinned model, image, L4, tier size, and workload",
        ],
        "credentials_recorded": False,
        "prompt_or_response_text_recorded": False,
    }
    (output_dir / "kv-tier-validation-report.json").write_text(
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
