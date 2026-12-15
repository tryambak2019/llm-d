"""Validation and reporting for one bounded live native Responses lifecycle."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .live_native_substrate_gate import LIVE_CONTRACT, validate_preflight_report

FUNCTION_NAME = "serve_topology1_offload_24g_native"
EXPECTED_MEMORY_MIB = 45_056
EXPECTED_CPU_CORES = 8.0
MAXIMUM_GPU_SECONDS = 600
EXPECTED_FUNCTION_TIMEOUT_SECONDS = 900
L4_USD_PER_SECOND = 0.000222
FUNCTION_ID_PATTERN = re.compile(r"\bfu-[A-Za-z0-9-]+\b")
CONTAINER_ID_PATTERN = re.compile(r"\bta-[A-Za-z0-9-]+\b")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def _app_record(records: Any, app_id: str) -> dict[str, Any] | None:
    if not isinstance(records, list):
        return None
    return next(
        (
            record
            for record in records
            if isinstance(record, dict) and record.get("app_id") == app_id
        ),
        None,
    )


def _zero_tasks(record: dict[str, Any] | None) -> bool:
    if record is None:
        return False
    try:
        return int(record.get("tasks", -1)) == 0
    except (TypeError, ValueError):
        return False


def validate_deployment(
    before: Any,
    after: Any,
    containers: Any,
    function_info: dict[str, Any],
    endpoint: str,
    preflight_report: dict[str, Any],
    expected_app_name: str,
) -> dict[str, Any]:
    errors = validate_preflight_report(preflight_report)
    app_id = str(function_info.get("app_id", ""))
    function_id = str(function_info.get("object_id", ""))
    app = _app_record(after, app_id)
    previous_ids = (
        {str(record.get("app_id")) for record in before if isinstance(record, dict)}
        if isinstance(before, list)
        else set()
    )
    web_info = function_info.get("web_info") or {}
    checks = {
        "fresh_app_identity": app_id.startswith("ap-") and app_id not in previous_ids,
        "unique_app_name": app is not None
        and app.get("description") == expected_app_name,
        "function_identity": function_id.startswith("fu-"),
        "function_name": function_info.get("name") == FUNCTION_NAME,
        "one_l4": function_info.get("gpus") == [["L4", 1]],
        "exact_cpu_request_and_limit": function_info.get("cpu")
        in ([EXPECTED_CPU_CORES, EXPECTED_CPU_CORES],
            (EXPECTED_CPU_CORES, EXPECTED_CPU_CORES),
            EXPECTED_CPU_CORES),
        "exact_memory_limit": function_info.get("memory_mib") == EXPECTED_MEMORY_MIB,
        "function_timeout_headroom": function_info.get("timeout")
        == EXPECTED_FUNCTION_TIMEOUT_SECONDS
        and EXPECTED_FUNCTION_TIMEOUT_SECONDS > MAXIMUM_GPU_SECONDS,
        "single_container_limit": function_info.get("max_containers") == 1,
        "scale_to_zero": function_info.get("min_containers") in (None, 0)
        and function_info.get("buffer_containers") in (None, 0),
        "continuation_window": function_info.get("scaledown_window")
        == LIVE_CONTRACT["scaledown_window_seconds"],
        "authenticated_endpoint": web_info.get("unauthenticated") is False,
        "endpoint_matches": _origin(str(web_info.get("web_url", "")))
        == _origin(endpoint),
        "no_attached_secrets": function_info.get("secrets") == [],
        "deployed_with_zero_tasks": app is not None
        and str(app.get("state", "")).lower() == "deployed"
        and _zero_tasks(app),
        "zero_running_containers": containers == [],
    }
    errors.extend(name for name, passed in checks.items() if not passed)
    return {
        "schema_version": 1,
        "stage": "live-native-responses-deployment-preflight",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "identity": {
            "app_id_sha256": hashlib.sha256(app_id.encode()).hexdigest(),
            "function_id_sha256": hashlib.sha256(function_id.encode()).hexdigest(),
        },
        "gpu_allocated": False,
        "credentials_recorded": False,
        "endpoint_recorded": False,
    }


def validate_runtime_identity(logs: list[Path]) -> dict[str, Any]:
    """Fail if Modal served the lifecycle from more than one runtime identity."""
    text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in logs
        if path.exists()
    )
    function_ids = sorted(set(FUNCTION_ID_PATTERN.findall(text)))
    container_ids = sorted(set(CONTAINER_ID_PATTERN.findall(text)))
    checks = {
        "single_function_identity": len(function_ids) == 1,
        "single_container_identity": len(container_ids) == 1,
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "live-native-responses-runtime-identity",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "identity": {
            "function_count": len(function_ids),
            "container_count": len(container_ids),
            "function_id_sha256": [
                hashlib.sha256(value.encode()).hexdigest() for value in function_ids
            ],
            "container_id_sha256": [
                hashlib.sha256(value.encode()).hexdigest() for value in container_ids
            ],
        },
        "raw_identity_recorded": False,
    }


def validate_cleanup(apps: Any, containers: Any, app_id: str) -> dict[str, Any]:
    app = _app_record(apps, app_id)
    app_stopped = app is None or (
        str(app.get("state", "")).lower() == "stopped" and _zero_tasks(app)
    )
    checks = {
        "app_stopped_with_zero_tasks": app_stopped,
        "zero_running_containers": containers == [],
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "live-native-responses-cleanup",
        "status": "passed" if not errors else "pending",
        "errors": errors,
        "checks": checks,
        "credentials_recorded": False,
        "endpoint_recorded": False,
    }


def lifecycle_report(output_dir: Path) -> dict[str, Any]:
    def optional(name: str) -> dict[str, Any]:
        path = output_dir / name
        return _load(path) if path.exists() else {}

    deployment = optional("deployment-preflight.json")
    substrate_readiness = optional("substrate-readiness.json")
    post_run_readiness = optional("post-run-substrate-readiness.json")
    native_fixture = optional("native-substrate-fixture/substrate-causal-gate.json")
    canary = optional("native-model-canary.json")
    workload = optional("substrate-causal-gate.json")
    cleanup = optional("cleanup-report.json")
    runtime_identity = optional("runtime-identity.json")
    gpu_window = optional("gpu-window.json")
    seconds = int(gpu_window.get("upper_bound_seconds", 0))
    checks = {
        "deployment_preflight": deployment.get("status") == "passed",
        "substrate_readiness": substrate_readiness.get("status") == "passed",
        "post_run_substrate_readiness": post_run_readiness.get("status")
        == "passed",
        "native_substrate_fixture": native_fixture.get("status") == "passed"
        and native_fixture.get("actor_count") == 5,
        "model_canary": canary.get("status") == "passed",
        "five_actor_workload": workload.get("status") == "passed"
        and workload.get("actor_count") == 5,
        "cleanup": cleanup.get("status") == "passed",
        "single_runtime_identity": runtime_identity.get("status") == "passed",
        "gpu_time_cap": 0 < seconds <= MAXIMUM_GPU_SECONDS,
        "watchdog_not_triggered": gpu_window.get("watchdog_triggered") is False,
        "app_stop_succeeded": gpu_window.get("app_stop_status") == 0,
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "live-native-responses-bounded-lifecycle",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "cost": {
            "gpu_upper_bound_seconds": seconds,
            "estimated_l4_usd": round(seconds * L4_USD_PER_SECOND, 6),
            "maximum_l4_usd": 0.135,
        },
        "credentials_recorded": False,
        "endpoint_recorded": False,
        "prompt_or_response_text_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    deployment = subparsers.add_parser("deployment")
    deployment.add_argument("--before", type=Path, required=True)
    deployment.add_argument("--after", type=Path, required=True)
    deployment.add_argument("--containers", type=Path, required=True)
    deployment.add_argument("--function-info", type=Path, required=True)
    deployment.add_argument("--endpoint", required=True)
    deployment.add_argument("--preflight-report", type=Path, required=True)
    deployment.add_argument("--app-name", required=True)
    cleanup = subparsers.add_parser("cleanup")
    cleanup.add_argument("--apps", type=Path, required=True)
    cleanup.add_argument("--containers", type=Path, required=True)
    cleanup.add_argument("--app-id", required=True)
    report = subparsers.add_parser("report")
    report.add_argument("--output-dir", type=Path, required=True)
    runtime = subparsers.add_parser("runtime")
    runtime.add_argument("--logs", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "deployment":
        result = validate_deployment(
            _load(args.before),
            _load(args.after),
            _load(args.containers),
            _load(args.function_info),
            args.endpoint,
            _load(args.preflight_report),
            args.app_name,
        )
    elif args.command == "cleanup":
        result = validate_cleanup(_load(args.apps), _load(args.containers), args.app_id)
    elif args.command == "report":
        result = lifecycle_report(args.output_dir)
    else:
        result = validate_runtime_identity(args.logs)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
