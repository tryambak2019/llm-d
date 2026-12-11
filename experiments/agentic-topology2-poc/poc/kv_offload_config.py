"""Validated contract for the bounded KV offload comparison."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parents[1] / "kv-offload-config.json"


def load_kv_offload_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if errors := validate_kv_offload_config(config):
        raise ValueError("invalid KV offload configuration: " + "; ".join(errors))
    return config


def validate_kv_offload_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if config.get("gpu") != "L4" or config.get("model") != "Qwen/Qwen3-1.7B":
        errors.append("the comparison requires the pinned model on one L4")
    if config.get("session_context_tokens") != 8192:
        errors.append("session_context_tokens must be 8192")
    if config.get("pressure_context_tokens") != 8192:
        errors.append("pressure_context_tokens must be 8192")
    pressure = config.get("pressure_requests", 0)
    if not 20 <= pressure <= 32:
        errors.append("pressure_requests must be between 20 and 32")
    if not 1 <= config.get("pressure_concurrency", 0) <= 8:
        errors.append("pressure_concurrency must be between 1 and 8")
    if not 3 <= config.get("repetitions", 0) <= 5:
        errors.append("repetitions must be between 3 and 5")
    if config.get("cpu_offload_bytes") != 20 * 1024**3:
        errors.append("cpu_offload_bytes must be exactly 20 GiB")
    cost = config.get("cost") or {}
    seconds = cost.get("maximum_gpu_seconds_per_arm", 0)
    rate = cost.get("l4_usd_per_second", 0)
    cap = cost.get("maximum_incremental_usd_per_arm", 0)
    if not 0 < seconds <= 1800 or rate <= 0 or seconds * rate > cap:
        errors.append("declared GPU time must remain under the per-arm cost cap")
    return errors
