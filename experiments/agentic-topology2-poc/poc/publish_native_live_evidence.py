"""Publish and verify security-reduced native live evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .publish_kv_tier_evidence import validate_publication_safety

REPORT_FILENAME = "run-report.json"
MANIFEST_FILENAME = "MANIFEST.json"
RAW_SUMS_FILENAME = "RAW-SHA256SUMS"
FORBIDDEN_KEYS = {
    "actor_uid",
    "actor_uids",
    "provider_response_id",
    "request_headers",
    "response_headers",
    "run_id",
    "tool_call_id",
}
FORBIDDEN_PATTERNS = (
    re.compile(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-"
        r"[89ab][0-9a-f]{3}-[0-9a-f]{12}\b",
        re.I,
    ),
    re.compile(r"\bchatcmpl-tool-[A-Za-z0-9-]+\b"),
    re.compile(r"\b(?:wk|ap|fu|ta)-[A-Za-z0-9-]+\b"),
)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"expected a JSON object: {path.name}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def validate_native_publication_safety(
    value: Any, path: tuple[str, ...] = ()
) -> None:
    validate_publication_safety(value, path)
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in FORBIDDEN_KEYS:
                location = ".".join(path + (key,))
                raise ValueError(f"forbidden native evidence key: {location}")
            validate_native_publication_safety(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            validate_native_publication_safety(child, path + (str(index),))
    elif isinstance(value, str):
        for pattern in FORBIDDEN_PATTERNS:
            if pattern.search(value):
                raise ValueError(
                    "forbidden native evidence value at "
                    f"{'.'.join(path)}: {pattern.pattern}"
                )


def _raw_hashes(raw_dir: Path) -> dict[str, str]:
    return {
        path.relative_to(raw_dir).as_posix(): sha256_file(path)
        for path in sorted(raw_dir.rglob("*"))
        if path.is_file()
    }


def _require_passed(name: str, report: dict[str, Any]) -> None:
    if report.get("status") != "passed" or report.get("errors"):
        raise ValueError(f"raw {name} did not pass")


def sanitize_run(raw_dir: Path) -> dict[str, Any]:
    lifecycle = _read_json(raw_dir / "lifecycle-report.json")
    deployment = _read_json(raw_dir / "deployment-preflight.json")
    readiness = _read_json(raw_dir / "substrate-readiness.json")
    post_readiness = _read_json(raw_dir / "post-run-substrate-readiness.json")
    fixture = _read_json(
        raw_dir / "native-substrate-fixture/substrate-causal-gate.json"
    )
    canary = _read_json(raw_dir / "native-model-canary.json")
    workload = _read_json(raw_dir / "substrate-causal-gate.json")
    runtime = _read_json(raw_dir / "runtime-identity.json")
    cleanup = _read_json(raw_dir / "cleanup-report.json")
    gpu_window = _read_json(raw_dir / "gpu-window.json")
    contract = _read_json(Path(__file__).parents[1] / "modal-config.json")

    for name, report in (
        ("lifecycle", lifecycle),
        ("deployment", deployment),
        ("readiness", readiness),
        ("post-run readiness", post_readiness),
        ("fixture", fixture),
        ("canary", canary),
        ("workload", workload),
        ("runtime identity", runtime),
        ("cleanup", cleanup),
    ):
        _require_passed(name, report)

    results = workload["results"]
    if len(results) != 5 or workload.get("actor_count") != 5:
        raise ValueError("raw live workload did not contain five actor results")
    source = workload["source"]
    checks = {
        **lifecycle["checks"],
        "post_run_substrate_readiness": post_readiness["status"] == "passed"
        and post_readiness["checks"]["all_actors_suspended"],
    }
    raw_hashes = _raw_hashes(raw_dir)
    report = {
        "schema_version": 1,
        "evidence_kind": "topology2-native-live-bounded-sanitized",
        "harness_source_revision": source["llm_d_commit"],
        "substrate_source_revision": source["agent_substrate_commit"],
        "raw_evidence_file_count": len(raw_hashes),
        "raw_evidence_sha256s_file": RAW_SUMS_FILENAME,
        "contract": {
            "gpu": contract["gpu"],
            "model": contract["model"],
            "model_revision": contract["model_revision"],
            "runtime_image": contract["runtime_image"],
            "max_containers": contract["max_containers"],
            "maximum_gpu_seconds": 600,
            "native_responses": contract["native_responses"],
        },
        "content_safety": {
            "credentials_recorded": False,
            "operational_identifiers_recorded": False,
            "provider_routes_recorded": False,
            "prompt_or_response_text_recorded": False,
            "raw_logs_recorded": False,
        },
        "checks": checks,
        "deployment": {
            "status": deployment["status"],
            "checks": deployment["checks"],
            "gpu_allocated_during_attestation": deployment["gpu_allocated"],
        },
        "substrate_readiness": {
            "before_live_run": readiness["checks"],
            "after_live_run": post_readiness["checks"],
            "actor_count": readiness["expected"]["actor_count"],
            "required_state": readiness["expected"]["actor_state"],
        },
        "local_native_fixture": {
            "status": fixture["status"],
            "actor_count": fixture["actor_count"],
            "failures": fixture["failures"],
            "lifecycle_valid": fixture["lifecycle"]["valid"],
            "negative_controls": fixture["negative_controls"],
        },
        "live_canary": {
            "status": canary["status"],
            "request_count": canary["request_count"],
            "actor_effects": canary["actor_effects"],
            "tool_name": canary["evidence"]["tool_name"],
            "argument_keys": canary["evidence"]["argument_keys"],
        },
        "live_workload": {
            "status": workload["status"],
            "actor_count": workload["actor_count"],
            "failures": workload["failures"],
            "negative_controls": workload["negative_controls"],
            "effect_count": sum(
                result["operation_delta"]["effects"] for result in results
            ),
            "operation_count": sum(
                result["operation_delta"]["operations"] for result in results
            ),
            "attempt_count": sum(
                result["operation_delta"]["attempts"] for result in results
            ),
            "duplicate_replay_count": sum(
                bool(result["tool_result_duplicate"]) for result in results
            ),
            "restart_recovery_count": sum(
                bool(result["recovered_after_restart"]) for result in results
            ),
            "all_turns_completed": all(
                result["turn_status"] == "completed" for result in results
            ),
            "all_histories_complete": all(
                result["history_roles"]
                == ["user", "assistant_tool_call", "tool", "assistant"]
                for result in results
            ),
            "lifecycle": {
                "valid": workload["lifecycle"]["valid"],
                "errors": workload["lifecycle"]["errors"],
                "actor_worker_seconds": workload["lifecycle"][
                    "actor_worker_seconds"
                ],
                "lifecycle_overhead_seconds": workload["lifecycle"][
                    "lifecycle_overhead_seconds"
                ],
                "no_wake_window_transition_count": workload["lifecycle"][
                    "no_wake_window_transition_count"
                ],
            },
        },
        "runtime_identity": {
            "checks": runtime["checks"],
            "function_count": runtime["identity"]["function_count"],
            "container_count": runtime["identity"]["container_count"],
        },
        "cleanup": {
            "status": cleanup["status"],
            "checks": cleanup["checks"],
            "app_stop_status": gpu_window["app_stop_status"],
            "watchdog_triggered": gpu_window["watchdog_triggered"],
        },
        "cost": lifecycle["cost"],
        "result": {
            "lifecycle_passed": True,
            "claim": (
                "The pinned live native Responses model selected validated state "
                "tools that caused five real suspended Substrate actors to commit "
                "durable effects and complete continuations in one bounded lifecycle."
            ),
            "interpretation_limits": [
                "one bounded lifecycle, not a production reliability result",
                "no p95, p99, throughput, or capacity claim",
                "identity originates in the experiment harness",
                "fault coverage is limited to the declared reply-loss and restart boundaries",
            ],
        },
    }
    if not all(checks.values()):
        raise ValueError("raw lifecycle contains a failed check")
    validate_native_publication_safety(report)
    return report


def publish_bundle(raw_dir: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    report = sanitize_run(raw_dir)
    _write_json(output_dir / REPORT_FILENAME, report)

    raw_hashes = _raw_hashes(raw_dir)
    (output_dir / RAW_SUMS_FILENAME).write_text(
        "".join(f"{digest}  {name}\n" for name, digest in raw_hashes.items()),
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "evidence_kind": "topology2-native-live-publication-manifest",
        "generator": "poc.publish_native_live_evidence",
        "source_revision": report["harness_source_revision"],
        "raw_evidence_file_count": len(raw_hashes),
        "raw_sha256s_file": RAW_SUMS_FILENAME,
        "raw_sha256s_file_sha256": sha256_file(output_dir / RAW_SUMS_FILENAME),
        "published_files": {
            REPORT_FILENAME: sha256_file(output_dir / REPORT_FILENAME)
        },
        "redaction_policy": "REDACTION.md",
    }
    validate_native_publication_safety(manifest)
    _write_json(output_dir / MANIFEST_FILENAME, manifest)
    verify_bundle(output_dir)


def verify_bundle(evidence_dir: Path) -> None:
    manifest = _read_json(evidence_dir / MANIFEST_FILENAME)
    report = _read_json(evidence_dir / REPORT_FILENAME)
    validate_native_publication_safety(manifest)
    validate_native_publication_safety(report)
    for filename, expected in manifest["published_files"].items():
        if sha256_file(evidence_dir / filename) != expected:
            raise ValueError(f"published native evidence hash mismatch: {filename}")
    raw_sums = evidence_dir / manifest["raw_sha256s_file"]
    if sha256_file(raw_sums) != manifest["raw_sha256s_file_sha256"]:
        raise ValueError("published native raw hash index mismatch")
    if len(raw_sums.read_text(encoding="utf-8").splitlines()) != manifest[
        "raw_evidence_file_count"
    ]:
        raise ValueError("published native raw hash count mismatch")
    if not report["result"]["lifecycle_passed"]:
        raise ValueError("published native lifecycle did not pass")
    if not all(report["checks"].values()):
        raise ValueError("published native lifecycle has a failed check")
    workload = report["live_workload"]
    if (
        workload["actor_count"] != 5
        or workload["effect_count"] != 5
        or workload["operation_count"] != 5
        or workload["duplicate_replay_count"] != 1
        or workload["restart_recovery_count"] != 1
        or not workload["all_turns_completed"]
        or not workload["all_histories_complete"]
        or not workload["lifecycle"]["valid"]
    ):
        raise ValueError("published native workload assertions do not pass")
    if any(report["content_safety"].values()):
        raise ValueError("published native report contains protected content")


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    publish = subparsers.add_parser("publish")
    publish.add_argument("--raw-dir", type=Path, required=True)
    publish.add_argument("--output-dir", type=Path, required=True)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "publish":
        publish_bundle(args.raw_dir, args.output_dir)
        print(f"Published sanitized native evidence to {args.output_dir}")
    else:
        verify_bundle(args.evidence_dir)
        print(f"Verified sanitized native evidence in {args.evidence_dir}")


if __name__ == "__main__":
    main()
