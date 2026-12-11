"""Validated contract for the mixed-session KV policy screening study."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parents[1] / "kv-screening-config.json"
POLICIES = ["no-prefetch", "synchronous-prefetch", "overlapped-prefetch"]


def load_kv_screening_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if errors := validate_kv_screening_config(config):
        raise ValueError("invalid KV screening configuration: " + "; ".join(errors))
    return config


def validate_kv_screening_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if config.get("gpu") != "L4" or config.get("model") != "Qwen/Qwen3-1.7B":
        errors.append("screening requires the pinned model on one L4")
    if config.get("session_context_tokens") != 8192:
        errors.append("session_context_tokens must be 8192")
    if config.get("policies") != POLICIES:
        errors.append("the three predeclared policies are required")
    sessions = config.get("sessions_per_idle_bucket", 0)
    if sessions != 45 or sessions % len(POLICIES):
        errors.append("sessions_per_idle_bucket must be 45 and policy-balanced")
    if config.get("idle_bucket_seconds") != [5, 30]:
        errors.append("idle buckets must be the predeclared 5 and 30 seconds")
    if config.get("offered_resumptions_per_second") != 0.3:
        errors.append("offered resumptions must be fixed at 0.3 per second")
    if config.get("maximum_in_flight_resumptions") != 2:
        errors.append("the in-flight resumption cap must be 2")
    if not 0 < config.get("overlap_lead_seconds", 0) <= 2:
        errors.append("overlap lead must be in (0, 2] seconds")
    if config.get("pressure_requests", 0) < 20:
        errors.append("at least 20 pressure requests are required")
    if config.get("pressure_concurrency") != 4:
        errors.append("pressure concurrency must be 4")
    cost = config.get("cost") or {}
    seconds = cost.get("maximum_gpu_seconds", 0)
    rate = cost.get("l4_usd_per_second", 0)
    gpu_cap = cost.get("maximum_gpu_usd", 0)
    total_cap = cost.get("maximum_total_modal_usd", 0)
    if not 0 < seconds <= 900 or rate <= 0 or seconds * rate > gpu_cap:
        errors.append("declared GPU time must remain within the $0.20 cap")
    if not gpu_cap < total_cap <= 0.35:
        errors.append("total Modal cap must be above GPU cap and at most $0.35")
    return errors
