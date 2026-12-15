"""Build sanitized GPU metrics, diagnostics, and raw-artifact manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .topology2_gpu_evidence import CREDENTIAL_PATTERNS


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _events(paths: list[Path], event: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(errors="replace").splitlines():
            start = line.find("{")
            if start < 0:
                continue
            try:
                value = json.loads(line[start:])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and value.get("event") == event:
                records.append(value)
    return records


def build(root: Path, config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    modal_logs = [root / "modal.local.log", root / "modal-tail.local.log"]
    samples = _events(modal_logs, "topology2_gpu_vllm_metrics")
    bridge_records = _events([root / "bridge.local.log"], "topology2_gpu_bridge_request")
    families = sorted(
        {name for sample in samples for name in (sample.get("metrics") or {})}
    )
    workload = _json(root / "workload-report.json") or {}
    provider = _json(root / "provider-collection.json") or {}
    timings = workload.get("timings") or {}
    phases = timings.get("inference_phases") or []
    expected_correlation = workload.get("correlation_sha256", "")
    correlations = {item.get("correlation_sha256", "") for item in bridge_records}
    provider_checks = provider.get("checks") or {}
    metric_checks = {
        "vllm_samples_present": bool(samples),
        "vllm_metric_families_present": bool(families),
        "provider_calls_collected": provider_checks.get("function_calls") is True,
        "provider_stats_collected": provider_checks.get("function_stats") is True,
        "provider_gpu_metrics_collected": provider_checks.get("function_metrics") is True,
        "provider_billing_collected": provider_checks.get("billing_before") is True
        and provider_checks.get("billing_after") is True,
        "lifecycle_timing_present": isinstance(timings.get("lifecycle_seconds"), (int, float)),
        "both_inference_phases_timed": {item.get("phase") for item in phases}
        == {"tool_selection", "continuation"},
        "request_count_bounded": 0 < int(workload.get("observed_bridge_requests", 0))
        <= int(config["bounds"]["maximum_requests"]),
        "correlation_continuous": bool(expected_correlation)
        and correlations == {expected_correlation},
        "router_metrics_snapshots_present": (root / "router-metrics-before.local.prom").is_file()
        and (root / "router-metrics-after.local.prom").is_file(),
    }
    metric_errors = [name for name, passed in metric_checks.items() if not passed]
    vllm_summary: dict[str, dict[str, float]] = {}
    for family in families:
        values = [
            float(sample["metrics"][family])
            for sample in samples
            if family in (sample.get("metrics") or {})
        ]
        if values:
            vllm_summary[family] = {
                "first": values[0],
                "last": values[-1],
                "maximum": max(values),
                "delta": max(0.0, values[-1] - values[0]),
            }
    bridge_elapsed = [
        float(item["elapsed_ms"])
        for item in bridge_records
        if isinstance(item.get("elapsed_ms"), (int, float))
    ]
    metrics = {
        "schema_version": 1,
        "stage": "topology2-gpu-observability-metrics",
        "status": "passed" if not metric_errors else "failed",
        "errors": metric_errors,
        "checks": metric_checks,
        "vllm_sample_count": len(samples),
        "vllm_metric_families": families,
        "vllm_summary": vllm_summary,
        "bridge_request_count": len(bridge_records),
        "bridge_elapsed_ms": {
            "minimum": min(bridge_elapsed) if bridge_elapsed else None,
            "maximum": max(bridge_elapsed) if bridge_elapsed else None,
            "mean": round(sum(bridge_elapsed) / len(bridge_elapsed), 3) if bridge_elapsed else None,
        },
        "workload_timings": timings,
        "provider_values_recorded": False,
        "credentials_recorded": False,
    }

    kube = _json(root / "bridge-kubernetes-before-delete.local.json")
    items = kube.get("items", []) if isinstance(kube, dict) else []
    pods = [item for item in items if item.get("kind") == "Pod"]
    restarts = sum(
        int(status.get("restartCount", 0))
        for pod in pods
        for status in (pod.get("status", {}).get("containerStatuses") or [])
    )
    events = _json(root / "bridge-events.local.json")
    event_items = events.get("items", []) if isinstance(events, dict) else []
    warnings = sum(item.get("type") == "Warning" for item in event_items)
    diagnostic_checks = {
        "kubernetes_snapshot_present": isinstance(kube, dict),
        "bridge_pod_observed": bool(pods),
        "bridge_logs_present": (root / "bridge.local.log").is_file(),
        "modal_logs_present": any(path.is_file() for path in modal_logs),
        "events_snapshot_present": isinstance(events, dict),
    }
    diagnostic_errors = [name for name, passed in diagnostic_checks.items() if not passed]
    diagnostics = {
        "schema_version": 1,
        "stage": "topology2-gpu-diagnostics",
        "status": "passed" if not diagnostic_errors else "failed",
        "errors": diagnostic_errors,
        "checks": diagnostic_checks,
        "bridge_pod_count": len(pods),
        "bridge_container_restarts": restarts,
        "kubernetes_warning_events": warnings,
        "raw_event_messages_recorded": False,
        "credentials_recorded": False,
    }

    artifact_pattern = re.compile(r"(?:\.local\.|\.local$|signals\.local\.jsonl$)")
    artifacts: list[dict[str, Any]] = []
    findings: list[dict[str, str]] = []
    for path in sorted(item for item in root.iterdir() if item.is_file()):
        if not artifact_pattern.search(path.name):
            continue
        data = path.read_bytes()
        text = data.decode("utf-8", errors="replace")
        for category, pattern in CREDENTIAL_PATTERNS:
            if pattern.search(text):
                findings.append({"path": path.name, "category": category})
        artifacts.append(
            {"path": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        )
    raw_manifest = {
        "schema_version": 1,
        "stage": "topology2-gpu-raw-artifact-manifest",
        "status": "passed" if artifacts and not findings else "failed",
        "errors": ([] if artifacts else ["no_raw_artifacts"]) + (["credential_finding"] if findings else []),
        "artifact_count": len(artifacts),
        "artifacts": artifacts,
        "credential_findings": findings,
        "raw_contents_recorded": False,
        "credentials_recorded": False if not findings else "unknown",
    }
    return metrics, diagnostics, raw_manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    for name, report in zip(
        ("metrics-report.json", "diagnostics-report.json", "raw-manifest.json"),
        build(args.root, config),
        strict=True,
    ):
        path = args.root / name
        path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        path.chmod(0o600)


if __name__ == "__main__":
    main()
