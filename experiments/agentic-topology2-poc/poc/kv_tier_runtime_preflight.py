"""Fail fast if the deployed 24 GiB endpoint cannot produce valid evidence."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .kv_tier_validation_config import load_kv_tier_validation_config
from .metric_evidence import load_json_events, load_metric_samples


REQUIRED_COUNTERS = (
    "vllm:external_prefix_cache_hits_total",
    "vllm:kv_offload_allocation_failure_total",
    "vllm:kv_offload_load_bytes_total",
    "vllm:kv_offload_load_time_total",
    "vllm:kv_offload_store_bytes_total",
    "vllm:kv_offload_store_time_total",
)


def _walk(value: Any):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _endpoint_root(endpoint: str) -> str:
    parsed = urlsplit(endpoint)
    path = parsed.path.removesuffix("/v1/completions").rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def validate_deployment(function_info: dict[str, Any], endpoint: str) -> list[str]:
    errors: list[str] = []
    values = list(_walk(function_info))
    urls = [
        value.rstrip("/")
        for value in values
        if isinstance(value, str) and value.startswith("https://")
    ]
    if _endpoint_root(endpoint) not in urls:
        errors.append("configured endpoint is not exposed by serve_topology1_offload_24g")
    serialized = json.dumps(function_info, sort_keys=True)
    if "L4" not in serialized:
        errors.append("deployed function metadata does not attest an L4")
    if not any(
        isinstance(value, int) and value in {49_152, 48 * 1024**3}
        for value in values
    ):
        errors.append("deployed function metadata does not attest 49,152 MiB memory")
    return errors


def validate_runtime(log_path: Path) -> tuple[list[str], dict[str, Any]]:
    config = load_kv_tier_validation_config()
    events = load_json_events(log_path)
    ready = [event for event in events if event.get("event") == "topology1_endpoint_ready"]
    samples = load_metric_samples(log_path)
    errors: list[str] = []
    if len(ready) != 1:
        errors.append(f"expected one endpoint-ready event, observed {len(ready)}")
    if len(samples) < 2:
        errors.append(f"expected at least two metric samples, observed {len(samples)}")
    event = ready[-1] if ready else {}
    expected = {
        "image": config["runtime_image"],
        "model": config["model"],
        "model_revision": config["model_revision"],
        "gpu": config["gpu"],
        "inference_hardware": "gpu",
        "kv_mode": "cpu-offload",
        "kv_offload_bytes": config["cpu_offload_bytes"],
        "modal_memory_bytes": config["modal_memory_bytes"],
        "metrics_sample_seconds": config["metrics_sample_seconds"],
        "function_timeout_seconds": config["cost"][
            "maximum_gpu_seconds_per_lifecycle"
        ],
    }
    for name, value in expected.items():
        if event.get(name) != value:
            errors.append(f"runtime {name} mismatch: {event.get(name)!r} != {value!r}")
    if (event.get("runtime_versions") or {}).get("vllm") != config["vllm_version"]:
        errors.append("runtime vLLM version does not match the frozen contract")
    if not (event.get("gpu_identity") or {}).get("uuid"):
        errors.append("runtime did not attest the NVIDIA GPU identity")
    command = event.get("vllm_command") or []
    if "OffloadingConnector" not in " ".join(command):
        errors.append("runtime command does not enable OffloadingConnector")
    if samples and any(sample.get("errors") for sample in samples):
        errors.append("preflight metric samples contain collection errors")
    emitted = {
        name.split("{", 1)[0]
        for sample in samples
        for name in (sample.get("vllm") or {})
    }
    missing = sorted(set(REQUIRED_COUNTERS) - emitted)
    if missing:
        errors.append("required vLLM counters missing: " + ", ".join(missing))
    memory_limits = {
        sample.get("memory", {}).get("cgroup_memory_max_bytes") for sample in samples
    }
    if memory_limits != {float(config["modal_memory_bytes"])}:
        errors.append(f"cgroup memory limit mismatch: {sorted(str(v) for v in memory_limits)}")
    function_ids = sorted(
        {
            event.get("modal_function_id")
            for event in ready
            if event.get("modal_function_id")
        }
    )
    task_ids = sorted(
        {
            event.get("modal_task_id")
            for event in ready
            if event.get("modal_task_id")
        }
    )
    if len(function_ids) != 1 or len(task_ids) != 1:
        errors.append("preflight did not resolve exactly one function and container")
    evidence = {
        "schema_version": 1,
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "expected_runtime": expected,
        "endpoint_ready_event": event,
        "metric_samples": len(samples),
        "required_counters": list(REQUIRED_COUNTERS),
        "emitted_metric_families": sorted(emitted),
        "modal_function_ids": function_ids,
        "modal_task_ids": task_ids,
        "credentials_recorded": False,
        "prompt_or_response_text_recorded": False,
    }
    return errors, evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--function-info", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.function_info) == bool(args.log):
        parser.error("provide exactly one of --function-info or --log")
    if args.function_info:
        endpoint = os.environ.get("TOPOLOGY2_INFERENCE_URL", "")
        errors = validate_deployment(json.loads(args.function_info.read_text()), endpoint)
        evidence = {
            "schema_version": 1,
            "status": "passed" if not errors else "failed",
            "errors": errors,
            "endpoint_root": _endpoint_root(endpoint),
            "credentials_recorded": False,
        }
    else:
        errors, evidence = validate_runtime(args.log)
    args.output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(json.dumps(evidence, indent=2, sort_keys=True))
    if errors:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
