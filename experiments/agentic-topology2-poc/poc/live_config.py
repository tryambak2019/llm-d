"""Single source of truth for the bounded Topology 2 Modal trial."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

CONTRACT = json.loads(
    (Path(__file__).parents[1] / "modal-config.json").read_text(encoding="utf-8")
)
DEFAULT_RUNTIME_IMAGE = CONTRACT["runtime_image"]
MODEL_ID = CONTRACT["model"]
MODEL_REVISION = CONTRACT["model_revision"]
MODAL_APP = CONTRACT["app"]


def public_config(endpoint: str = "") -> dict[str, Any]:
    parsed = urlsplit(endpoint)
    return {
        "schema_version": 1,
        "modal": {
            "app": MODAL_APP,
            "gpu": CONTRACT["gpu"],
            "cpu_request_cores": CONTRACT["cpu_request_cores"],
            "cpu_limit_cores": CONTRACT["cpu_limit_cores"],
            "image": os.environ.get("TOPOLOGY2_MODAL_IMAGE", DEFAULT_RUNTIME_IMAGE),
            "max_containers": CONTRACT["max_containers"],
            "min_containers": CONTRACT["min_containers"],
            "proxy_auth_required": CONTRACT["proxy_auth_required"],
            "scaledown_window_seconds": CONTRACT["scaledown_window_seconds"],
            "function_timeout_seconds": int(
                os.environ.get(
                    "TOPOLOGY2_FUNCTION_TIMEOUT_SECONDS",
                    str(CONTRACT["function_timeout_seconds"]),
                )
            ),
            "startup_timeout_seconds": CONTRACT["startup_timeout_seconds"],
        },
        "inference": {
            "endpoint_host": parsed.hostname,
            "endpoint_path": parsed.path,
            "max_tokens": int(
                os.environ.get("TOPOLOGY2_MAX_TOKENS", str(CONTRACT["max_tokens"]))
            ),
            "model": os.environ.get("TOPOLOGY2_INFERENCE_MODEL", MODEL_ID),
            "model_revision": MODEL_REVISION,
            "temperature": CONTRACT["temperature"],
            "timeout_seconds": float(
                os.environ.get(
                    "TOPOLOGY2_INFERENCE_TIMEOUT",
                    str(CONTRACT["inference_timeout_seconds"]),
                )
            ),
        },
        "trial": {
            "actor_count": int(
                os.environ.get("TOPOLOGY2_ACTOR_COUNT", str(CONTRACT["actor_count"]))
            ),
            "repetitions": int(
                os.environ.get("TOPOLOGY2_REPETITIONS", str(CONTRACT["repetitions"]))
            ),
        },
        "scope": CONTRACT["scope"],
        "rca": {
            "client_events": "events.jsonl",
            "comparison": "comparison.json",
            "modal_logs": "modal.log",
            "modal_log_tail": "modal-tail.log",
            "modal_warmup": "warmup.json",
            "substrate_lifecycle": "substrate-lifecycle.jsonl",
            "secrets_recorded": False,
            "server_processes": ["vllm", "epp", "envoy"],
            "warmup_before_comparison": True,
        },
    }


def validate_config(config: dict[str, Any], *, require_live: bool) -> list[str]:
    errors = []
    image = str(config["modal"]["image"])
    if "@sha256:" not in image:
        errors.append("TOPOLOGY2_MODAL_IMAGE must be an immutable image digest")
    if config["modal"].get("cpu_request_cores") != 8.0:
        errors.append("Modal CPU request must be exactly eight physical cores")
    if config["modal"].get("cpu_limit_cores") != 8.0:
        errors.append("Modal CPU hard limit must be exactly eight physical cores")
    inference = config["inference"]
    if inference["model"] != CONTRACT["model"]:
        errors.append("TOPOLOGY2_INFERENCE_MODEL must match the pinned model")
    if inference["max_tokens"] != CONTRACT["max_tokens"]:
        errors.append("TOPOLOGY2_MAX_TOKENS must match the bounded contract")
    if inference["max_tokens"] < 1 or inference["max_tokens"] > 256:
        errors.append("TOPOLOGY2_MAX_TOKENS must be between 1 and 256")
    if inference["timeout_seconds"] <= 0 or inference["timeout_seconds"] > 300:
        errors.append("TOPOLOGY2_INFERENCE_TIMEOUT must be in (0, 300]")
    if config["trial"]["actor_count"] != 5:
        errors.append("the bounded comparison requires exactly five actors")
    if config["trial"]["repetitions"] != CONTRACT["repetitions"]:
        errors.append("TOPOLOGY2_REPETITIONS must match the bounded contract")
    if require_live:
        endpoint = os.environ.get("TOPOLOGY2_INFERENCE_URL", "")
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" or not parsed.hostname:
            errors.append("TOPOLOGY2_INFERENCE_URL must be an HTTPS endpoint")
        if parsed.path.rstrip("/") != "/v1/completions":
            errors.append("TOPOLOGY2_INFERENCE_URL must end in /v1/completions")
        if not os.environ.get("MODAL_KEY") or not os.environ.get("MODAL_SECRET"):
            errors.append("MODAL_KEY and MODAL_SECRET are both required")
    return errors
