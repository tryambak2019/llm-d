"""Fail-closed authorization input for an integrated Topology 2 GPU run."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


ROOT = Path(__file__).parents[1]


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"expected JSON object: {path}")
    return value


def _git_identity(path: Path) -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(path), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()

    return {
        "name": path.name,
        "revision": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain")),
        "path_recorded": False,
    }


def _git_is_ancestor(path: Path, revision: str) -> bool:
    return subprocess.run(
        ["git", "-C", str(path), "merge-base", "--is-ancestor", revision, "HEAD"],
        capture_output=True,
        timeout=30,
    ).returncode == 0


def evaluate(
    capability: dict[str, Any],
    protocol_model: dict[str, Any],
    kind_gate: dict[str, Any],
    repositories: dict[str, Path],
) -> dict[str, Any]:
    contract = _load(ROOT / "pre-gpu-gate-config.json")
    modal = _load(ROOT / "modal-config.json")
    errors: list[str] = []
    checks: dict[str, bool] = {
        "zero_gpu_capability_preflight": capability.get("status") == "passed"
        and capability.get("gpu_allocated") is False,
        "zero_gpu_protocol_model": protocol_model.get("status") == "passed"
        and protocol_model.get("stage") == "zero-gpu-cross-plane-protocol-model"
        and protocol_model.get("gpu_allocated") is False,
        "kind_gate_passed": kind_gate.get("status") == "passed",
        "kind_gate_zero_gpu": kind_gate.get("gpu_allocated") is False,
        "integrated_runtime_declared": (modal.get("scope") or {}).get(
            "integrated_topology2_cross_plane"
        )
        is True,
    }
    protocol_checks = protocol_model.get("checks") or {}
    for name in contract["required_protocol_model_checks"]:
        checks[f"protocol:{name}"] = protocol_checks.get(name) is True
    kind_checks = kind_gate.get("checks") or {}
    for name in contract["required_kind_checks"]:
        checks[f"kind:{name}"] = kind_checks.get(name) is True
    emitted = set(kind_gate.get("emitted_metric_families") or [])
    for name in contract["required_metric_families"]:
        checks[f"metric:{name}"] = name in emitted

    identities: dict[str, Any] = {}
    for name, path in repositories.items():
        try:
            identities[name] = _git_identity(path)
        except (OSError, subprocess.SubprocessError):
            identities[name] = {"name": path.name, "unavailable": True, "path_recorded": False}
        checks[f"source:{name}:available"] = not identities[name].get("unavailable", False)
        checks[f"source:{name}:clean"] = identities[name].get("dirty") is False
    for name, revision_key in (
        ("llmd", "expected_llmd_protocol_revision"),
        ("router", "expected_router_revision"),
        ("substrate", "expected_substrate_revision"),
    ):
        try:
            checks[f"{name}_candidate_revision"] = _git_is_ancestor(
                repositories[name], contract[revision_key]
            )
        except (OSError, subprocess.SubprocessError):
            checks[f"{name}_candidate_revision"] = False
    errors.extend(name for name, passed in checks.items() if not passed)
    return {
        "schema_version": 1,
        "stage": "integrated-topology2-pre-gpu-gate",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "source_identities": identities,
        "required_metric_families": contract["required_metric_families"],
        "gpu_allocated": False,
        "network_requests_made": False,
        "credentials_recorded": False,
        "paths_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--capability-report", type=Path, required=True)
    parser.add_argument("--protocol-model-report", type=Path, required=True)
    parser.add_argument("--kind-gate-report", type=Path, required=True)
    parser.add_argument("--llmd-source", type=Path, required=True)
    parser.add_argument("--router-source", type=Path, required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(
        _load(args.capability_report),
        _load(args.protocol_model_report),
        _load(args.kind_gate_report),
        {"llmd": args.llmd_source, "router": args.router_source, "substrate": args.substrate_source},
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
