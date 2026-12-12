"""Validated contract for the isolated CPU-tier retention sweep."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parents[1] / "kv-retention-config.json"
POINTS = [1, 4, 8, 12, 16]


def load_kv_retention_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if errors := validate_kv_retention_config(config):
        raise ValueError("invalid KV retention configuration: " + "; ".join(errors))
    return config


def validate_kv_retention_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if config.get("gpu") != "L4" or config.get("model") != "Qwen/Qwen3-1.7B":
        errors.append("retention sweep requires the pinned model on one L4")
    if config.get("session_context_tokens") != 8192:
        errors.append("session_context_tokens must be 8192")
    if config.get("kv_block_tokens") != 64:
        errors.append("kv_block_tokens must match the 64-token connector block")
    if config.get("kv_bytes_per_token") != 114_688:
        errors.append("kv_bytes_per_token must match the pinned model KV layout")
    if config.get("maximum_prompt_token_error_fraction") != 0.05:
        errors.append("prompt token error tolerance must be 5 percent")
    if config.get("session_count_points") != POINTS:
        errors.append("session_count_points must be the predeclared sweep")
    if config.get("independent_app_lifecycle_per_point") is not True:
        errors.append("each point must use an independent app lifecycle")
    if config.get("screening_repetitions_per_point") != 1:
        errors.append("the first-stage screen must run each point once")
    if config.get("boundary_confirmation_repetitions") != 2:
        errors.append("the boundary and preceding point require two total runs")
    if config.get("maximum_live_lifecycles") != 7:
        errors.append("the adaptive sweep must remain capped at seven lifecycles")
    if config.get("pressure_requests") != 20:
        errors.append("pressure_requests must remain fixed at 20")
    if config.get("pressure_context_tokens") != 8192:
        errors.append("pressure_context_tokens must be 8192")
    if config.get("pressure_concurrency") != 2:
        errors.append("pressure_concurrency must be 2")
    if config.get("seed_concurrency") != 2:
        errors.append("seed_concurrency must be 2")
    if config.get("settle_seconds", 0) < 3:
        errors.append("settle_seconds must cover three metric intervals")
    gates = config.get("gates") or {}
    if gates.get("require_negative_control_miss") is not True:
        errors.append("an unseeded negative-control miss is required")
    if not gates.get("require_store_bytes") or not gates.get("require_load_bytes"):
        errors.append("store and load byte evidence are required")
    if not gates.get("require_external_hit"):
        errors.append("external hit evidence is required")
    if gates.get("require_all_seeded_replays_retained") is not True:
        errors.append("every seeded replay must show complete retention")
    if gates.get("maximum_allocation_failures") != 0:
        errors.append("allocation failures must remain zero")
    cost = config.get("cost") or {}
    seconds = cost.get("maximum_gpu_seconds_per_lifecycle", 0)
    rate = cost.get("l4_usd_per_second", 0)
    per_run = cost.get("maximum_gpu_usd_per_lifecycle", 0)
    aggregate = cost.get("maximum_aggregate_gpu_usd", 0)
    total = cost.get("maximum_aggregate_modal_usd", 0)
    if not 0 < seconds <= 600 or rate <= 0 or seconds * rate > per_run:
        errors.append("per-lifecycle GPU time must remain within the $0.135 cap")
    if per_run * config.get("maximum_live_lifecycles", 0) > aggregate:
        errors.append("maximum lifecycles exceed the aggregate GPU cap")
    if not aggregate < total <= 1.0:
        errors.append("aggregate Modal cap must be above GPU cap and at most $1")
    return errors
