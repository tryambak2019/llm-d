"""Validated configuration for the opt-in live performance study."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parents[1] / "performance-config.json"


def load_performance_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    errors = validate_performance_config(config)
    if errors:
        raise ValueError("invalid performance configuration: " + "; ".join(errors))
    return config


def validate_performance_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if config.get("gpu") != "L4":
        errors.append("the bounded study requires one L4")
    if config.get("model") != "Qwen/Qwen3-1.7B":
        errors.append("the study must use the pinned model")
    if config.get("lifecycle_repetitions") != 10:
        errors.append("the performance study requires ten paired repetitions")

    cost = config.get("cost") or {}
    gpu_seconds = cost.get("maximum_gpu_seconds", 0)
    rate = cost.get("l4_usd_per_second", 0)
    cap = cost.get("maximum_incremental_usd", 0)
    if not 0 < gpu_seconds <= 3600:
        errors.append("maximum_gpu_seconds must be in (0, 3600]")
    if rate <= 0 or cap <= 0 or gpu_seconds * rate > cap:
        errors.append("declared GPU time must remain under the cost cap")

    capacity = config.get("capacity") or {}
    contexts = capacity.get("context_token_targets") or []
    concurrency = capacity.get("concurrency") or []
    if contexts != sorted(set(contexts)) or not contexts or contexts[-1] > 16384:
        errors.append("capacity contexts must be unique, ordered, and at most 16384")
    if concurrency != sorted(set(concurrency)) or not concurrency:
        errors.append("capacity concurrency must be unique and ordered")
    if concurrency[-1] > 32:
        errors.append("capacity concurrency must not exceed 32")
    if not 1 <= capacity.get("waves", 0) <= 3:
        errors.append("capacity waves must be between 1 and 3")
    if not 5 <= capacity.get("baseline_requests", 0) <= 20:
        errors.append("capacity baseline_requests must be between 5 and 20")
    if not 1 <= capacity.get("max_output_tokens", 0) <= 256:
        errors.append("capacity max_output_tokens must be between 1 and 256")

    kv = config.get("kv_cache") or {}
    ratios = kv.get("shared_prefix_ratios") or []
    if ratios != [0.0, 0.5, 0.9]:
        errors.append("KV study requires the predeclared 0/50/90 percent ratios")
    if kv.get("pressure_concurrency", 0) > 32:
        errors.append("KV pressure concurrency must not exceed 32")
    if not 1 <= kv.get("repetitions", 0) <= 5:
        errors.append("KV repetitions must be between 1 and 5")
    return errors
