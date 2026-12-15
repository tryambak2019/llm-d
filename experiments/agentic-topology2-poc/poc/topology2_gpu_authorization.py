"""Fail-closed authorization for the separate Topology-2 GPU harness."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any


IMMUTABLE = re.compile(r"^ghcr\.io/[^@]+@sha256:[0-9a-f]{64}$")


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"expected JSON object: {path.name}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()


def evaluate(
    config: dict[str, Any],
    integrated: dict[str, Any],
    qualification: dict[str, Any],
    repositories: dict[str, Path],
    *,
    report_age_seconds: float,
) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    checks["explicit_config_authorization"] = config.get("gpu_run_authorized") is True
    checks["topology2_scope"] = (
        config.get("scope", {}).get("integrated_topology2_cross_plane") is True
        and config.get("scope", {}).get("topology1_harness_reused") is False
    )
    checks["immutable_runtime_image"] = bool(
        IMMUTABLE.fullmatch(str(config.get("runtime_image", "")))
    )
    checks["immutable_bridge_image"] = bool(
        IMMUTABLE.fullmatch(str(config.get("bridge_image", "")))
    )
    checks["integrated_stage"] = (
        integrated.get("stage") == "integrated-topology2-pre-gpu-gate"
    )
    checks["integrated_passed"] = (
        integrated.get("status") == "passed"
        and integrated.get("errors") == []
        and integrated.get("gpu_allocated") is False
    )
    integrated_checks = integrated.get("checks") or {}
    checks["all_integrated_checks_true"] = bool(integrated_checks) and all(
        value is True for value in integrated_checks.values()
    )
    checks["fresh_integrated_report"] = 0 <= report_age_seconds <= int(
        config["bounds"]["maximum_preflight_age_seconds"]
    )
    qualification_checks = qualification.get("checks") or {}
    positive_qualification_checks = {
        name: value for name, value in qualification_checks.items()
        if name != "gpu_workload_scheduled"
    }
    checks["deployed_cpu_gate_passed"] = (
        qualification.get("stage") == "deployed-topology2-zero-gpu-integration"
        and qualification.get("status") == "passed"
        and bool(positive_qualification_checks)
        and all(value is True for value in positive_qualification_checks.values())
        and qualification_checks.get("gpu_workload_scheduled") is False
        and all(
            value is True
            for value in (qualification.get("first_principles_acceptance") or {}).values()
        )
    )
    expected_images = {
        "router_epp": config.get("router_image"),
        "substrate_ateapi": config.get("substrate_image"),
    }
    checks["integrated_images_match"] = integrated.get("image_references") == expected_images

    identities = integrated.get("source_identities") or {}
    for name, path in repositories.items():
        expected = config["source_revisions"][name]
        try:
            head = _git(path, "rev-parse", "HEAD")
            dirty = bool(_git(path, "status", "--porcelain"))
            ancestor = subprocess.run(
                ["git", "-C", str(path), "merge-base", "--is-ancestor", expected, head],
                timeout=30,
            ).returncode == 0
        except (OSError, subprocess.SubprocessError):
            head, dirty, ancestor = "", True, False
        checks[f"source:{name}:clean"] = not dirty
        checks[f"source:{name}:qualified_revision_ancestor"] = ancestor
        if name in {"router", "substrate"}:
            checks[f"source:{name}:integrated_identity"] = (
                identities.get(name, {}).get("revision") == expected
            )

    resources = config.get("resources") or {}
    bounds = config.get("bounds") or {}
    checks["one_l4"] = resources.get("gpu") == "L4" and resources.get("gpu_count") == 1
    checks["one_container"] = resources.get("max_containers") == 1
    checks["scale_to_zero"] = (
        resources.get("min_containers") == 0
        and resources.get("buffer_containers") == 0
    )
    checks["watchdog_precedes_function_timeout"] = (
        0 < bounds.get("maximum_gpu_seconds", 0)
        < resources.get("function_timeout_seconds", 0)
    )
    checks["bounded_cost"] = (
        bounds.get("maximum_gpu_seconds", 0) * bounds.get("l4_usd_per_second", 0)
        <= bounds.get("maximum_gpu_usd", 0)
    )
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-harness-authorization",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "report_age_seconds": round(report_age_seconds, 3),
        "credentials_recorded": False,
        "gpu_allocated": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--integrated-report", type=Path, required=True)
    parser.add_argument("--qualification-report", type=Path, required=True)
    parser.add_argument("--llmd-source", type=Path, required=True)
    parser.add_argument("--router-source", type=Path, required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(
        _load(args.config),
        _load(args.integrated_report),
        _load(args.qualification_report),
        {
            "llmd": args.llmd_source,
            "router": args.router_source,
            "substrate": args.substrate_source,
        },
        report_age_seconds=time.time() - args.integrated_report.stat().st_mtime,
    )
    result["input_sha256"] = {
        "config": _sha256(args.config),
        "integrated_report": _sha256(args.integrated_report),
        "qualification_report": _sha256(args.qualification_report),
    }
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
