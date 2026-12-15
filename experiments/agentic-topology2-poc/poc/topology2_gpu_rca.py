"""Fail-closed RCA for every Topology-2 GPU harness termination path."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


SOURCES = (
    ("run_state", "run-state.json", True),
    ("authorization", "authorization-report.json", True),
    ("deployment", "deployment-report.json", True),
    ("runtime_identity", "runtime-identity.json", True),
    ("signals", "signal-report.json", True),
    ("workload", "workload-report.json", True),
    ("cleanup", "cleanup-report.json", True),
    ("gpu_window", "gpu-window.json", True),
    ("metrics", "metrics-report.json", True),
    ("diagnostics", "diagnostics-report.json", True),
    ("raw_manifest", "raw-manifest.json", True),
)
CATEGORIES = (
    ("authorization_or_provenance_failure", ("authorization", "source", "image", "preflight")),
    ("deployment_or_gpu_startup_failure", ("deployment", "runtime_identity", "gpu_window")),
    ("authentication_or_identity_failure", ("jwt", "identity", "mtls", "principal")),
    ("router_signal_or_transport_failure", ("signals", "transport", "sequence", "gap")),
    ("substrate_policy_or_actor_control_failure", ("suspend", "resume", "actor", "policy")),
    ("inference_or_tool_workload_failure", ("workload", "inference", "tool", "model")),
    ("cleanup_or_cost_bound_failure", ("cleanup", "watchdog", "stop", "gpu_window")),
    ("gpu_metrics_or_provider_evidence_failure", ("metrics", "billing", "stats", "calls", "vllm")),
    ("kubernetes_or_artifact_diagnostics_failure", ("diagnostics", "kubernetes", "artifact", "manifest")),
)


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def build_report(root: Path) -> dict[str, Any]:
    failures: list[str] = []
    missing: list[str] = []
    observed: list[str] = []
    run_state = _load(root / "run-state.json")
    if run_state and int(run_state.get("exit_code", 1)) != 0:
        failures.append("runner:nonzero_exit")
    for source, filename, always_required in SOURCES:
        evidence = _load(root / filename)
        if not evidence:
            missing.append(source)
            if always_required:
                failures.append(f"missing:{source}")
            continue
        observed.append(source)
        if evidence.get("status") == "not_started":
            if run_state.get("status") == "passed":
                failures.append(f"not_started:{source}")
        elif evidence.get("status") != "passed":
            failures.append(f"failed:{source}")
        for error in evidence.get("errors") or []:
            failures.append(f"{source}:{error}")

    if "run_state" in observed:
        phase_order = [name for name, _, _ in SOURCES]
        last_index = max(phase_order.index(name) for name in observed)
        for name in phase_order[: last_index + 1]:
            if name not in observed and name not in {"gpu_window"}:
                failures.append(f"missing:{name}")

    searchable = " ".join(failures).lower()
    category = "none"
    if failures:
        category = "unclassified_failure"
        for candidate, terms in CATEGORIES:
            if any(term in searchable for term in terms):
                category = candidate
                break
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-harness-rca",
        "status": "passed" if not failures else "failed",
        "primary_category": category,
        "failure_sources": sorted(set(item.split(":", 1)[-1] for item in failures)),
        "missing_sources": missing,
        "observed_sources": observed,
        "failed_phase": run_state.get("current_phase", "unknown"),
        "last_completed_phase": run_state.get("last_completed_phase", "none"),
        "runner_exit_code": run_state.get("exit_code"),
        "raw_error_messages_recorded": False,
        "credentials_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build_report(args.root)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
