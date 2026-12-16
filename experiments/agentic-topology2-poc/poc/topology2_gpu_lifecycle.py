"""Deployment, signal, runtime, and cleanup validators for Topology-2 GPU."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any


FUNCTION_ID = re.compile(r"\bfu-[A-Za-z0-9-]+\b")
CONTAINER_ID = re.compile(r"\bta-[A-Za-z0-9-]+\b")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_deployment(
    config: dict[str, Any], function: dict[str, Any], apps: Any, containers: Any
) -> dict[str, Any]:
    app_id = str(function.get("app_id", ""))
    app = next(
        (item for item in apps if isinstance(item, dict) and item.get("app_id") == app_id),
        None,
    ) if isinstance(apps, list) else None
    resources = config["resources"]
    checks = {
        "function_name": function.get("name") == config["function"],
        "one_l4": function.get("gpus") == [["L4", 1]],
        "exact_cpu": function.get("cpu") in (
            [resources["cpu_request_cores"], resources["cpu_limit_cores"]],
            resources["cpu_request_cores"],
        ),
        "exact_memory": function.get("memory_mib") == resources["memory_mib"],
        "timeout": function.get("timeout") == resources["function_timeout_seconds"],
        "one_container": function.get("max_containers") == 1,
        "scale_to_zero": function.get("min_containers") in (None, 0)
        and function.get("buffer_containers") in (None, 0),
        "authenticated_endpoint": (function.get("web_info") or {}).get("unauthenticated") is False,
        "no_attached_secrets": function.get("secrets") == [],
        "deployed_zero_tasks": app is not None
        and str(app.get("state", "")).lower() == "deployed"
        and int(app.get("tasks", -1)) == 0,
        "zero_containers_before_request": containers == [],
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-deployment",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "app_id": app_id,
        "function_id": str(function.get("object_id", "")),
        "endpoint": str((function.get("web_info") or {}).get("web_url", "")),
        "gpu_allocated": False,
        "credentials_recorded": False,
    }


def validate_runtime(config: dict[str, Any], logs: list[Path]) -> dict[str, Any]:
    text = "\n".join(path.read_text(errors="replace") for path in logs if path.exists())
    records = []
    seen_ready_lines: set[str] = set()
    for line in text.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            value = json.loads(line[start:])
        except json.JSONDecodeError:
            continue
        # The follow log and the final tail are overlapping snapshots.  Count a
        # byte-identical provider log line once, while preserving genuinely
        # distinct readiness events (whose timestamp/identity prefix differs).
        if (
            value.get("event") == "topology2_gpu_inference_ready"
            and line not in seen_ready_lines
        ):
            records.append(value)
            seen_ready_lines.add(line)
    functions = sorted(set(FUNCTION_ID.findall(text)))
    containers = sorted(set(CONTAINER_ID.findall(text)))
    ready = records[-1] if records else {}
    checks = {
        "one_ready_event": len(records) == 1,
        "runtime_image": ready.get("runtime_image") == config["runtime_image"],
        "model_revision": ready.get("model_revision") == config["model_revision"],
        "inference_only": ready.get("control_plane_embedded") is False,
        "single_function": len(functions) == 1,
        "single_container": len(containers) == 1,
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-runtime-identity",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "identity_sha256": {
            "functions": [hashlib.sha256(item.encode()).hexdigest() for item in functions],
            "containers": [hashlib.sha256(item.encode()).hexdigest() for item in containers],
        },
        "raw_identity_recorded": False,
    }


def validate_signals(
    config: dict[str, Any], path: Path, correlation_sha256: str = ""
) -> dict[str, Any]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    actor = config["actor"]
    principal = "spiffe://cluster.local/ns/topology2-cpu-gate/sa/topology2-cpu-gate-epp"
    selected = [
        row for row in rows
        if (row.get("req") or {}).get("actor_uid") == actor["uid"]
    ]
    kinds = {(row.get("req") or {}).get("kind") for row in selected}
    decisions = [decision for row in selected for decision in (row.get("resp") or {}).get("decisions", [])]
    checks = {
        "all_four_router_signals": {
            "session_waits", "inference_pool_saturation", "tool_call_started", "turn_ended"
        }.issubset(kinds),
        "mtls_principal": bool(selected)
        and all((row.get("principal") or {}).get("ID") == principal for row in selected),
        "no_control_errors": bool(selected) and all(row.get("err") is None for row in selected),
        "wait_suspended": any(
            item.get("action") == "suspend" and item.get("reason") == "model_wait"
            for item in decisions
        ),
        "tool_resumed": any(
            item.get("action") == "resume" and item.get("reason") == "tool_call"
            for item in decisions
        ),
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-cross-plane-signals",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "signal_count": len(selected),
        "selection": {
            "actor_uid": actor["uid"],
            "run_window_bounded": True,
            "workload_correlation_sha256": correlation_sha256,
            "correlation_propagated_to_control_plane": False,
        },
        "credentials_recorded": False,
    }


def validate_cleanup(apps: Any, containers: Any, app_id: str, bridge_present: bool) -> dict[str, Any]:
    app = next(
        (item for item in apps if isinstance(item, dict) and item.get("app_id") == app_id),
        None,
    ) if isinstance(apps, list) else None
    checks = {
        "app_stopped": app is None or (
            str(app.get("state", "")).lower() == "stopped" and int(app.get("tasks", -1)) == 0
        ),
        "zero_gpu_containers": containers == [],
        "bridge_deleted": not bridge_present,
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-cleanup",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "credentials_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    deployment = sub.add_parser("deployment")
    deployment.add_argument("--function", type=Path, required=True)
    deployment.add_argument("--apps", type=Path, required=True)
    deployment.add_argument("--containers", type=Path, required=True)
    runtime = sub.add_parser("runtime")
    runtime.add_argument("--logs", type=Path, nargs="+", required=True)
    signals = sub.add_parser("signals")
    signals.add_argument("--logs", type=Path, required=True)
    signals.add_argument("--correlation-sha256", default="")
    cleanup = sub.add_parser("cleanup")
    cleanup.add_argument("--apps", type=Path, required=True)
    cleanup.add_argument("--containers", type=Path, required=True)
    cleanup.add_argument("--app-id", required=True)
    cleanup.add_argument("--bridge-present", action="store_true")
    args = parser.parse_args()
    config = _load(args.config)
    if args.command == "deployment":
        result = validate_deployment(config, _load(args.function), _load(args.apps), _load(args.containers))
    elif args.command == "runtime":
        result = validate_runtime(config, args.logs)
    elif args.command == "signals":
        result = validate_signals(config, args.logs, args.correlation_sha256)
    else:
        result = validate_cleanup(_load(args.apps), _load(args.containers), args.app_id, args.bridge_present)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
