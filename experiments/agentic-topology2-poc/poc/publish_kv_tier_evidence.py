"""Publish and verify a security-reduced KV-tier evidence bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

LIFECYCLE_FILENAMES = {
    1: "lifecycle-1-report.json",
    2: "lifecycle-2-report.json",
}
AGGREGATE_FILENAME = "aggregate-report.json"
MANIFEST_FILENAME = "MANIFEST.json"
RAW_SUMS_FILENAME = "RAW-SHA256SUMS"

FORBIDDEN_KEYS = {
    "app_id",
    "cgroup_identity",
    "completion_id",
    "container_id",
    "endpoint",
    "endpoint_host",
    "endpoint_root",
    "function_id",
    "gpu_uuid",
    "image_id",
    "modal_app",
    "modal_app_ids",
    "modal_function_id",
    "modal_function_ids",
    "modal_task_id",
    "modal_task_ids",
    "process_pid",
    "run_dir",
    "task_id",
    "volume_id",
    "wall_time",
    "web_url",
}
FORBIDDEN_VALUE_PATTERNS = (
    re.compile(r"/Users/"),
    re.compile(r"https?://[^\s\"]*\.modal\.run"),
    re.compile(r"\b(?:ap|fu|ta)-[A-Za-z0-9]+\b"),
    re.compile(r"\bGPU-[0-9A-Fa-f-]+\b"),
    re.compile(r"\bcmpl-[A-Za-z0-9-]+\b"),
)


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _identifier_digest(value: str) -> str:
    return _sha256_bytes(value.encode("utf-8"))


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"expected a JSON object: {path}")
    return value


def _public_window(window: dict[str, Any]) -> dict[str, Any]:
    return {
        key: window.get(key)
        for key in (
            "before_series_emitted",
            "before_value",
            "after_series_emitted",
            "after_value",
            "delta",
            "missing_series_semantics",
            "reason",
            "valid",
        )
    }


def _single(values: list[str], name: str) -> str:
    if len(values) != 1 or not values[0]:
        raise ValueError(f"expected exactly one {name}")
    return values[0]


def sanitize_lifecycle(
    raw: dict[str, Any], *, source_sha256: str, source_revision: str
) -> dict[str, Any]:
    lifecycle_index = raw["lifecycle_index"]
    if lifecycle_index not in LIFECYCLE_FILENAMES:
        raise ValueError(f"unexpected lifecycle index: {lifecycle_index}")
    if not re.fullmatch(r"[0-9a-f]{40}", source_revision):
        raise ValueError("source revision must be a full lowercase Git SHA")

    ready_events = raw.get("endpoint_ready_events", [])
    if len(ready_events) != 1:
        raise ValueError("expected exactly one endpoint-ready event")
    ready = ready_events[0]
    app_id = raw["modal_app"]["app_id"]
    function_id = _single(raw["modal_function_ids"], "Modal Function ID")
    task_id = _single(raw["modal_task_ids"], "Modal task ID")
    gpu_uuid = ready.get("gpu_identity", {}).get("uuid")

    replays = []
    for replay in raw["replays"]:
        replays.append(
            {
                "request_id": replay["request_id"],
                "retention_status": replay["retention_status"],
                "http_status": replay["http_status"],
                "finish_reason": replay["finish_reason"],
                "error_type": replay["error_type"],
                "latency_seconds": replay["latency_seconds"],
                "ttft_seconds": replay["ttft_seconds"],
                "usage": replay["usage"],
                "expected_external_hits": replay["expected_external_hits"],
                "expected_load_bytes": replay["expected_load_bytes"],
                "exact_external_hits": replay["exact_external_hits"],
                "exact_load_bytes": replay["exact_load_bytes"],
                "load_time_recorded": replay["load_time_recorded"],
                "metric_windows": {
                    name: _public_window(window)
                    for name, window in replay["metric_windows"].items()
                },
            }
        )

    identity_digests = {
        "app_sha256": _identifier_digest(app_id),
        "function_sha256": _identifier_digest(function_id),
        "task_sha256": _identifier_digest(task_id),
    }
    if gpu_uuid:
        identity_digests["gpu_sha256"] = _identifier_digest(gpu_uuid)

    return {
        "schema_version": 1,
        "evidence_kind": "topology2-kv-tier-lifecycle-sanitized",
        "raw_source_sha256": source_sha256,
        "harness_source_revision": source_revision,
        "lifecycle_index": lifecycle_index,
        "identity_digests": identity_digests,
        "contract": {
            "gpu": raw["gpu"],
            "model": raw["model"],
            "model_revision": ready["model_revision"],
            "runtime_image": ready["image"],
            "runtime_versions": ready["runtime_versions"],
            "cpu_offload_bytes": ready["kv_offload_bytes"],
            "modal_memory_bytes": ready["modal_memory_bytes"],
            "session_count": raw["replays"][0]["session_count"],
            "replay_order": raw["replay_order"],
        },
        "content_safety": {
            "credentials_recorded": raw["credentials_recorded"],
            "prompt_or_response_text_recorded": raw["prompt_or_response_text_recorded"],
        },
        "result": {
            "lifecycle_valid": raw["lifecycle_valid"],
            "lifecycle_passed": raw["lifecycle_passed"],
            "invalid_reasons": raw["invalid_reasons"],
            "stop_reasons": raw["stop_reasons"],
            "request_count": raw["request_count"],
            "request_errors": raw["request_errors"],
            "requests_reconciled": raw["requests_reconciled"],
            "runtime_contract_passed": raw["runtime_contract_passed"],
            "workload_completed_under_hard_memory_limit": raw[
                "workload_completed_under_hard_memory_limit"
            ],
            "complete_replays": raw["complete_replays"],
            "negative_control_miss": raw["negative_control_miss"],
            "allocation_failures_observed": raw["allocation_failures_observed"],
        },
        "checks": raw["checks"],
        "validity_checks": raw["validity_checks"],
        "outcome_checks": raw["outcome_checks"],
        "memory": {
            "hard_limit_bytes": raw["hard_memory_limit_bytes"],
            "cgroup_memory_max_bytes": raw["cgroup_memory_max_bytes"],
            "cgroup_memory_peak_bytes": raw["cgroup_memory_peak_bytes"],
            "process_tree_sampled_peak_rss_bytes": raw[
                "process_tree_sampled_peak_rss_bytes"
            ],
        },
        "telemetry": {
            "metric_sample_count": raw["metric_sample_count"],
            "metric_samples_with_errors": raw["metric_samples_with_errors"],
            "maximum_metric_gap_seconds_observed": raw[
                "maximum_metric_gap_seconds_observed"
            ],
            "allocation_failure_window": _public_window(
                raw["allocation_failure_window"]
            ),
        },
        "capacity": {
            "expected_pre_replay_store_bytes": raw["expected_pre_replay_store_bytes"],
            "pre_replay_store_windows": {
                name: _public_window(window)
                for name, window in raw["pre_replay_store_windows"].items()
            },
            "negative_control_windows": {
                name: _public_window(window)
                for name, window in raw["negative_control_windows"].items()
            },
            "replays": replays,
        },
        "cost": {
            "gpu_upper_bound_seconds": raw["gpu_upper_bound_seconds"],
            "estimated_gpu_cost_usd": raw["estimated_gpu_cost_usd"],
            "estimated_memory_cost_usd": raw["estimated_memory_cost_usd"],
            "estimated_modal_cost_excluding_cpu_usd": raw[
                "estimated_modal_cost_excluding_cpu_usd"
            ],
        },
        "interpretation_limits": raw["interpretation_limits"],
    }


def sanitize_aggregate(
    raw: dict[str, Any],
    *,
    source_sha256: str,
    lifecycles: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "evidence_kind": "topology2-kv-tier-aggregate-sanitized",
        "raw_source_sha256": source_sha256,
        "lifecycle_raw_source_sha256": [
            lifecycle["raw_source_sha256"] for lifecycle in lifecycles
        ],
        "lifecycle_identity_digests": [
            {
                "lifecycle_index": lifecycle["lifecycle_index"],
                **lifecycle["identity_digests"],
            }
            for lifecycle in lifecycles
        ],
        "cpu_offload_bytes": raw["cpu_offload_bytes"],
        "modal_memory_bytes": raw["modal_memory_bytes"],
        "session_count": raw["session_count"],
        "pressure_requests": raw["pressure_requests"],
        "lifecycle_count": raw["lifecycle_count"],
        "lifecycle_indices": raw["lifecycle_indices"],
        "aggregate_gpu_upper_bound_seconds": raw["aggregate_gpu_upper_bound_seconds"],
        "estimated_aggregate_gpu_cost_usd": raw["estimated_aggregate_gpu_cost_usd"],
        "estimated_aggregate_memory_cost_usd": raw[
            "estimated_aggregate_memory_cost_usd"
        ],
        "estimated_aggregate_cpu_cost_usd": raw.get(
            "estimated_aggregate_cpu_cost_usd"
        ),
        "estimated_aggregate_modal_cost_usd": raw.get(
            "estimated_aggregate_modal_cost_usd",
            raw.get("estimated_aggregate_modal_cost_excluding_cpu_usd"),
        ),
        "aggregate_modal_cost_headroom_usd": raw.get(
            "aggregate_modal_cost_headroom_usd",
            raw.get("aggregate_modal_cpu_cost_headroom_usd"),
        ),
        "checks": raw["checks"],
        "validation_passed": raw["validation_passed"],
        "stop_reasons": raw["stop_reasons"],
        "conclusion": raw["conclusion"],
        "confidence": raw["confidence"],
        "interpretation_limits": raw["interpretation_limits"],
    }


def validate_publication_safety(value: Any, path: tuple[str, ...] = ()) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in FORBIDDEN_KEYS:
                raise ValueError(f"forbidden published key: {'.'.join(path + (key,))}")
            validate_publication_safety(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            validate_publication_safety(child, path + (str(index),))
    elif isinstance(value, str):
        for pattern in FORBIDDEN_VALUE_PATTERNS:
            if pattern.search(value):
                raise ValueError(
                    f"forbidden published value at {'.'.join(path)}: {pattern.pattern}"
                )


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def publish_bundle(
    *,
    lifecycle_paths: list[Path],
    source_revisions: list[str],
    aggregate_path: Path,
    output_dir: Path,
) -> None:
    if len(lifecycle_paths) != 2 or len(source_revisions) != 2:
        raise ValueError("exactly two lifecycle reports and revisions are required")
    output_dir.mkdir(parents=True, exist_ok=True)

    lifecycles = []
    raw_sources: dict[str, str] = {}
    for path, revision in zip(lifecycle_paths, source_revisions, strict=True):
        raw_sha = sha256_file(path)
        sanitized = sanitize_lifecycle(
            _read_json(path), source_sha256=raw_sha, source_revision=revision
        )
        validate_publication_safety(sanitized)
        index = sanitized["lifecycle_index"]
        filename = LIFECYCLE_FILENAMES[index]
        _write_json(output_dir / filename, sanitized)
        lifecycles.append(sanitized)
        raw_sources[f"raw-lifecycle-{index}-report.json"] = raw_sha

    lifecycles.sort(key=lambda item: item["lifecycle_index"])
    aggregate_sha = sha256_file(aggregate_path)
    aggregate = sanitize_aggregate(
        _read_json(aggregate_path),
        source_sha256=aggregate_sha,
        lifecycles=lifecycles,
    )
    validate_publication_safety(aggregate)
    _write_json(output_dir / AGGREGATE_FILENAME, aggregate)
    raw_sources["raw-aggregate-report.json"] = aggregate_sha

    published_files = {
        filename: sha256_file(output_dir / filename)
        for filename in (*LIFECYCLE_FILENAMES.values(), AGGREGATE_FILENAME)
    }
    manifest = {
        "schema_version": 1,
        "evidence_kind": "topology2-kv-tier-publication-manifest",
        "generator": "poc.publish_kv_tier_evidence",
        "source_revisions": {
            str(index): revision
            for index, revision in enumerate(source_revisions, start=1)
        },
        "raw_sources": raw_sources,
        "published_files": published_files,
        "redaction_policy": "REDACTION.md",
    }
    validate_publication_safety(manifest)
    _write_json(output_dir / MANIFEST_FILENAME, manifest)
    (output_dir / RAW_SUMS_FILENAME).write_text(
        "".join(f"{digest}  {name}\n" for name, digest in sorted(raw_sources.items())),
        encoding="utf-8",
    )
    verify_bundle(output_dir)


def verify_bundle(evidence_dir: Path) -> None:
    manifest = _read_json(evidence_dir / MANIFEST_FILENAME)
    validate_publication_safety(manifest)
    for filename, expected_sha in manifest["published_files"].items():
        actual_sha = sha256_file(evidence_dir / filename)
        if actual_sha != expected_sha:
            raise ValueError(f"published evidence hash mismatch: {filename}")

    lifecycles = [
        _read_json(evidence_dir / LIFECYCLE_FILENAMES[index]) for index in (1, 2)
    ]
    aggregate = _read_json(evidence_dir / AGGREGATE_FILENAME)
    for value in (*lifecycles, aggregate):
        validate_publication_safety(value)

    if [item["lifecycle_index"] for item in lifecycles] != [1, 2]:
        raise ValueError("published lifecycle indices are not [1, 2]")
    for lifecycle in lifecycles:
        if not lifecycle["result"]["lifecycle_valid"]:
            raise ValueError("published lifecycle is invalid")
        if not lifecycle["result"]["lifecycle_passed"]:
            raise ValueError("published lifecycle did not pass")
        if lifecycle["result"]["request_count"] != 29:
            raise ValueError("published lifecycle request count is not 29")
        if any(lifecycle["content_safety"].values()):
            raise ValueError("published lifecycle reports recorded protected content")
        if not all(lifecycle["checks"].values()):
            raise ValueError("published lifecycle has a failed check")

    for identity_key in ("app_sha256", "function_sha256", "task_sha256"):
        digests = [item["identity_digests"][identity_key] for item in lifecycles]
        if len(set(digests)) != 2:
            raise ValueError(f"lifecycle identity is not independent: {identity_key}")
        if not all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in digests):
            raise ValueError(f"invalid lifecycle identity digest: {identity_key}")

    if not aggregate["validation_passed"] or not all(aggregate["checks"].values()):
        raise ValueError("published aggregate did not pass")
    if aggregate["aggregate_gpu_upper_bound_seconds"] != sum(
        item["cost"]["gpu_upper_bound_seconds"] for item in lifecycles
    ):
        raise ValueError("published aggregate GPU seconds do not reconcile")
    if aggregate["lifecycle_raw_source_sha256"] != [
        item["raw_source_sha256"] for item in lifecycles
    ]:
        raise ValueError("published aggregate raw lifecycle hashes do not reconcile")


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    publish = subparsers.add_parser("publish")
    publish.add_argument("--lifecycle-1-report", type=Path, required=True)
    publish.add_argument("--lifecycle-1-source-revision", required=True)
    publish.add_argument("--lifecycle-2-report", type=Path, required=True)
    publish.add_argument("--lifecycle-2-source-revision", required=True)
    publish.add_argument("--aggregate-report", type=Path, required=True)
    publish.add_argument("--output-dir", type=Path, required=True)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "publish":
        publish_bundle(
            lifecycle_paths=[args.lifecycle_1_report, args.lifecycle_2_report],
            source_revisions=[
                args.lifecycle_1_source_revision,
                args.lifecycle_2_source_revision,
            ],
            aggregate_path=args.aggregate_report,
            output_dir=args.output_dir,
        )
        print(f"Published sanitized evidence to {args.output_dir}")
    else:
        verify_bundle(args.evidence_dir)
        print(f"Verified sanitized evidence in {args.evidence_dir}")


if __name__ == "__main__":
    main()
