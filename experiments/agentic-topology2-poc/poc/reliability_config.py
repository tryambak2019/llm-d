"""Validated contract for the bounded 8K reliability study."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parents[1] / "reliability-config.json"


def validate_reliability_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if config.get("gpu") != "L4":
        errors.append("the reliability study requires one L4")
    if config.get("model") != "Qwen/Qwen3-1.7B":
        errors.append("the reliability study must use the pinned model")
    if config.get("context_token_target") != 8192:
        errors.append("the targeted reliability context must be 8192 tokens")
    if config.get("measured_requests_per_point", 0) < 30:
        errors.append("each point requires at least 30 measured requests")
    if not 1 <= config.get("warmup_requests_per_point", 0) <= 10:
        errors.append("warmup_requests_per_point must be between 1 and 10")
    if not 1 <= config.get("max_output_tokens", 0) <= 256:
        errors.append("max_output_tokens must be between 1 and 256")

    expected_points = [(1, 0.15), (2, 0.3), (4, 0.6)]
    points = [
        (point.get("concurrency_cap"), point.get("offered_requests_per_second"))
        for point in config.get("points") or []
    ]
    if points != expected_points:
        errors.append("points must be the predeclared 1/2/4 caps at 0.15/0.3/0.6 rps")

    thresholds = config.get("thresholds") or {}
    if thresholds.get("maximum_error_rate") != 0.0:
        errors.append("the bounded reliability gate requires zero request errors")
    if thresholds.get("maximum_p95_schedule_lag_seconds") != 2.0:
        errors.append("the schedule-lag threshold must be two seconds")
    if thresholds.get("maximum_p95_ttft_multiplier") != 2.0:
        errors.append("the TTFT threshold must be two times the serial reference")

    cost = config.get("cost") or {}
    seconds = cost.get("maximum_gpu_seconds", 0)
    rate = cost.get("l4_usd_per_second", 0)
    cap = cost.get("maximum_incremental_usd", 0)
    if not 0 < seconds <= 1800:
        errors.append("maximum_gpu_seconds must be in (0, 1800]")
    if rate <= 0 or cap <= 0 or seconds * rate > cap:
        errors.append("declared GPU time must remain under the cost cap")
    return errors


def load_reliability_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    errors = validate_reliability_config(config)
    if errors:
        raise ValueError("invalid reliability configuration: " + "; ".join(errors))
    return config
