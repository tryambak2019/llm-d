"""Validated contract for the 24 GiB, four-session retention check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parents[1] / "kv-tier-validation-config.json"
GIB = 1024**3


def load_kv_tier_validation_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if errors := validate_kv_tier_validation_config(config):
        raise ValueError(
            "invalid KV tier validation configuration: " + "; ".join(errors)
        )
    return config


def validate_kv_tier_validation_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != 2:
        errors.append("schema_version must be 2")
    if config.get("model") != "Qwen/Qwen3-1.7B":
        errors.append("the pinned Qwen3-1.7B model is required")
    if config.get("model_revision") != "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e":
        errors.append("the pinned model revision is required")
    image = config.get("runtime_image", "")
    if image != (
        "ghcr.io/tryambak2019/llm-d-agentic-topology2-modal@sha256:"
        "077ddd9f5f8291de68332a6a5a71381e7d002e92a135ef35ab18e422d7c06f03"
    ):
        errors.append("the exact pinned runtime image is required")
    if config.get("vllm_version") != "0.31.0":
        errors.append("the exact vLLM version is required")
    if config.get("modal_client_version") != "1.7.0":
        errors.append("the exact Modal client version is required")
    if config.get("gpu") != "L4":
        errors.append("one L4 is required")
    if config.get("modal_cpu_request_cores") != 8.0:
        errors.append("Modal CPU request must be exactly eight physical cores")
    if config.get("modal_cpu_limit_cores") != 8.0:
        errors.append("Modal CPU hard limit must be exactly eight physical cores")
    if config.get("modal_memory_bytes") != 44 * GIB:
        errors.append("Modal memory request and hard limit must be exactly 44 GiB")
    if "maximum_memory_peak_bytes" in config:
        errors.append("memory.peak must not be an acceptance threshold")
    if config.get("cpu_offload_bytes") != 24 * GIB:
        errors.append("the CPU KV tier must be exactly 24 GiB")
    if config.get("session_count") != 4:
        errors.append("exactly four seeded sessions are required")
    if config.get("session_context_tokens") != 8192:
        errors.append("session prompts must target 8,192 tokens")
    if config.get("pressure_context_tokens") != 8192:
        errors.append("pressure prompts must target 8,192 tokens")
    if config.get("kv_block_tokens") != 64:
        errors.append("the connector block size must be 64 tokens")
    if config.get("kv_bytes_per_token") != 114_688:
        errors.append("KV bytes per token must match the pinned model")
    if config.get("maximum_prompt_token_error_fraction") != 0.05:
        errors.append("prompt-token tolerance must remain five percent")
    fixed = {
        "pressure_requests": 20,
        "pressure_concurrency": 2,
        "seed_concurrency": 2,
        "seed_output_tokens": 1,
        "pressure_output_tokens": 1,
        "control_output_tokens": 1,
        "replay_output_tokens": 32,
        "valid_lifecycles_required": 2,
        "maximum_valid_lifecycles": 2,
    }
    for name, expected in fixed.items():
        if config.get(name) != expected:
            errors.append(f"{name} must be {expected}")
    if config.get("settle_seconds") != 3.0:
        errors.append("settle_seconds must be exactly three")
    if config.get("metrics_sample_seconds") != 1.0:
        errors.append("metrics must be sampled once per second")
    if config.get("maximum_metric_gap_seconds") != 2.5:
        errors.append("the maximum metric gap must be 2.5 seconds")
    if config.get("replay_orders") != [[1, 2, 3, 4], [4, 3, 2, 1]]:
        errors.append("the two fixed forward and reverse replay orders are required")
    if config.get("automatic_replacement_of_invalid_lifecycle") is not False:
        errors.append("invalid lifecycles must not be replaced automatically")
    gates = config.get("gates") or {}
    required_true = (
        "require_exact_pre_replay_store_bytes",
        "require_exact_replay_load_bytes",
        "require_exact_replay_external_hits",
        "require_negative_control_miss",
        "require_store_and_load_time",
        "require_bracketing_samples",
        "require_exact_hard_memory_limit",
        "require_workload_completion_under_hard_limit",
        "require_no_oom_termination",
        "record_memory_peak_if_available",
        "record_process_tree_rss_if_available",
    )
    if any(gates.get(name) is not True for name in required_true):
        errors.append("all evidence gates must remain enabled")
    if gates.get("expected_requests_per_lifecycle") != 29:
        errors.append("each lifecycle must reconcile exactly 29 requests")
    if gates.get("maximum_request_errors") != 0:
        errors.append("request errors must remain zero")
    if gates.get("maximum_metric_samples_with_errors") != 0:
        errors.append("telemetry sample errors must remain zero")
    if gates.get("maximum_allocation_failures") != 0:
        errors.append("allocation failures must remain zero")
    cost = config.get("cost") or {}
    if cost.get("maximum_gpu_seconds_per_lifecycle") != 600:
        errors.append("each lifecycle must stop within 600 GPU-seconds")
    if cost.get("maximum_aggregate_gpu_seconds") != 1200:
        errors.append("aggregate GPU time must be capped at 1,200 seconds")
    rate = cost.get("l4_usd_per_second", 0)
    if rate * 600 > cost.get("maximum_gpu_usd_per_lifecycle", 0):
        errors.append("the per-lifecycle L4 dollar cap does not cover its time cap")
    if cost.get("maximum_gpu_usd_per_lifecycle") != 0.135:
        errors.append("the per-lifecycle L4 cap must be $0.135")
    if cost.get("maximum_aggregate_gpu_usd") != 0.27:
        errors.append("the aggregate L4 cap must be $0.27")
    if cost.get("maximum_modal_usd_per_lifecycle") != 0.325:
        errors.append("the per-lifecycle total Modal cap must be $0.325")
    if cost.get("maximum_aggregate_modal_usd") != 0.65:
        errors.append("the aggregate Modal cap must be $0.65")
    if cost.get("l4_usd_per_second") != 0.000222:
        errors.append("the verified Modal L4 rate must be $0.000222 per second")
    if cost.get("memory_usd_per_gib_second") != 0.00000222:
        errors.append("the verified Modal memory rate must be $0.00000222/GiB/s")
    if cost.get("cpu_usd_per_core_second") != 0.0000131:
        errors.append("the verified Modal CPU rate must be $0.0000131/core/s")
    maximum_seconds = cost.get("maximum_gpu_seconds_per_lifecycle", 0)
    estimated_per_lifecycle = maximum_seconds * (
        cost.get("l4_usd_per_second", 0)
        + 44 * cost.get("memory_usd_per_gib_second", 0)
        + 8 * cost.get("cpu_usd_per_core_second", 0)
    )
    if estimated_per_lifecycle > cost.get("maximum_modal_usd_per_lifecycle", 0):
        errors.append("the per-lifecycle total cap does not cover pinned resources")
    if 2 * estimated_per_lifecycle > cost.get("maximum_aggregate_modal_usd", 0):
        errors.append("the aggregate total cap does not cover two pinned lifecycles")
    return errors
