"""Classify a bounded Topology 2 run from its machine-readable evidence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


CATEGORIES = (
    ("configuration_or_version_mismatch", ("preflight", "contract", "config")),
    ("modal_scheduling_startup_or_l4_driver", ("deployment", "runtime_identity")),
    ("authentication_or_identity_rejection", ("identity", "auth", "canary")),
    ("agent_substrate_read_list_failure", ("substrate_readiness", "substrate")),
    ("epp_reconciliation_failure", ("reconciliation", "epp")),
    ("thunder_state_or_accounting_failure", ("thunder", "accounting")),
    ("actor_lifecycle_failure", ("actor", "suspend", "resume")),
    ("kv_offload_load_or_release_failure", ("kv", "offload", "prefetch", "release")),
    ("inference_or_runtime_failure", ("inference", "model", "request")),
    ("harness_or_evidence_failure", ("cleanup", "telemetry", "evidence", "bundle")),
)


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}


def build_report(root: Path) -> dict[str, Any]:
    sources = {
        "deployment": _load(root / "deployment-preflight.json"),
        "lifecycle": _load(root / "lifecycle-report.json"),
        "runtime_identity": _load(root / "runtime-identity.json"),
        "substrate_readiness": _load(root / "post-run-substrate-readiness.json"),
        "workload": _load(root / "substrate-causal-gate.json"),
        "kv": _load(root / "kv-tier-validation-report.json"),
    }
    raw_failure_signals: list[str] = []
    failure_sources: set[str] = set()
    missing: list[str] = []
    for source, evidence in sources.items():
        if not evidence:
            missing.append(source)
            continue
        if evidence.get("status") in {"failed", "pending"}:
            failure_sources.add(source)
            raw_failure_signals.extend(
                f"{source}:{item}" for item in evidence.get("errors", [])
            )
        if evidence.get("lifecycle_passed") is False:
            failure_sources.add(source)
            raw_failure_signals.extend(
                f"{source}:{item}" for item in evidence.get("stop_reasons", [])
            )
    searchable = " ".join(raw_failure_signals).lower()
    primary = "none"
    if raw_failure_signals:
        primary = "unclassified_failure"
        for category, terms in CATEGORIES:
            if any(term in searchable for term in terms):
                primary = category
                break
    elif not any(sources.values()):
        primary = "insufficient_evidence"
        failure_sources.add("evidence")
    return {
        "schema_version": 1,
        "status": "passed" if not failure_sources else "failed",
        "primary_category": primary,
        "failure_sources": sorted(failure_sources),
        "missing_optional_sources": missing,
        "category_order": [name for name, _ in CATEGORIES],
        "raw_error_messages_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build_report(args.root)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
