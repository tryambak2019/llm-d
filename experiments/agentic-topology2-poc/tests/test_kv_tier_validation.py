from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from poc.kv_tier_validation_aggregate import build_aggregate
from poc.kv_tier_validation_config import (
    load_kv_tier_validation_config,
    validate_kv_tier_validation_config,
)
from poc.kv_tier_validation_report import build_report


def _request(
    phase: str,
    request_id: str,
    started: float,
    prompt_tokens: int,
    completion_tokens: int = 1,
) -> dict:
    return {
        "phase": phase,
        "request_id": request_id,
        "started_epoch": started,
        "completed_epoch": started + 0.5,
        "error_type": None,
        "ttft_seconds": 0.2,
        "latency_seconds": 0.5,
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def _write_lifecycle(
    root: Path,
    lifecycle_index: int,
    *,
    load_overshoot: int = 0,
    omit_sample_at: int | None = None,
    memory_peak: int | None = None,
    memory_limit: int | None = None,
    include_process_rss: bool = True,
    gpu_seconds: int = 100,
    app_stop_status: int = 0,
    function_id: str | None = None,
    task_id: str | None = None,
) -> None:
    config = load_kv_tier_validation_config()
    replay_order = config["replay_orders"][lifecycle_index - 1]
    rows = []
    for index in range(1, 5):
        rows.append(_request("seed", f"seed-4-{index}", 11 + index, 8191))
    for index in range(1, 21):
        rows.append(_request("pressure", f"pressure-4-{index}", 20 + index, 8192))
    control = _request("unseeded-control", "unseeded-control-4", 70, 8193)
    rows.append(control)
    replays = []
    for position, index in enumerate(replay_order):
        row = _request("replay", f"replay-4-{index}", 80 + position * 5, 8191, 32)
        replays.append(row)
        rows.append(row)
    study = {
        "model": config["model"],
        "gpu": config["gpu"],
        "session_count": 4,
        "lifecycle_index": lifecycle_index,
        "replay_order": replay_order,
        "baseline_epoch": 10,
        "pre_replay_epoch": 75,
        "elapsed_seconds": 100,
        "seed_prompt_tokens": [8191] * 4,
        "pressure_prompt_tokens": [8192] * 20,
        "control": control,
        "replays": replays,
    }
    root.mkdir(parents=True)
    (root / "metrics").mkdir()
    (root / "kv-retention-study.json").write_text(json.dumps(study))
    (root / "retention-request-results.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows)
    )
    (root / "modal-app-state-before.json").write_text(
        json.dumps(
            [
                {
                    "App ID": f"ap-validation-{lifecycle_index}",
                    "Description": "llmd-agentic-topology1",
                    "State": "deployed",
                }
            ]
        )
    )
    (root / "gpu-window.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "started_epoch": 1,
                "stopped_epoch": 1 + gpu_seconds,
                "upper_bound_seconds": gpu_seconds,
                "app_stop_status": app_stop_status,
                "watchdog_triggered": False,
            }
        )
    )

    block_bytes = config["kv_block_tokens"] * config["kv_bytes_per_token"]
    expected_store = (4 * 127 + 21 * 128) * block_bytes
    replay_load = 8128 * config["kv_bytes_per_token"]
    samples = []
    for second in range(9, 99):
        if second == omit_sample_at:
            continue
        completed_replays = sum(row["completed_epoch"] < second for row in replays)
        metrics = {
            "vllm:kv_offload_store_bytes_total": expected_store if second >= 72 else 0,
            "vllm:kv_offload_store_time_total": 1.0 if second >= 72 else 0,
            "vllm:kv_offload_load_bytes_total": completed_replays * replay_load,
            "vllm:kv_offload_load_time_total": completed_replays * 0.1,
            "vllm:external_prefix_cache_hits_total": completed_replays * 8128,
            "vllm:kv_offload_allocation_failure_total": 0,
        }
        if load_overshoot and completed_replays:
            metrics["vllm:kv_offload_load_bytes_total"] += load_overshoot
        samples.append(
            {
                "schema_version": 1,
                "wall_time": float(second),
                "monotonic_ns": second,
                "errors": [],
                "metrics": metrics,
            }
        )
    (root / "metrics/vllm-timeseries.jsonl").write_text(
        "".join(json.dumps(sample) + "\n" for sample in samples)
    )
    function_id = function_id or f"fu-validation-{lifecycle_index}"
    task_id = task_id or f"ta-validation-{lifecycle_index}"
    ready = {
        "event": "topology1_endpoint_ready",
        "image": config["runtime_image"],
        "model": config["model"],
        "model_revision": config["model_revision"],
        "gpu": config["gpu"],
        "kv_offload_bytes": config["cpu_offload_bytes"],
        "modal_memory_bytes": config["modal_memory_bytes"],
        "runtime_versions": {"vllm": config["vllm_version"]},
        "metrics_sample_seconds": config["metrics_sample_seconds"],
        "process_pid": 1,
        "cgroup_identity": "0::/",
    }
    memory_summary = {
        "cgroup_memory_max_bytes": {
            "minimum": memory_limit or config["modal_memory_bytes"],
            "maximum": memory_limit or config["modal_memory_bytes"],
            "mean": memory_limit or config["modal_memory_bytes"],
        },
    }
    if memory_peak is not None:
        memory_summary["cgroup_memory_peak_bytes"] = {
            "minimum": memory_peak,
            "maximum": memory_peak,
            "mean": memory_peak,
        }
    if include_process_rss:
        memory_summary["process_tree_rss_bytes"] = {
            "minimum": 30 * 1024**3,
            "maximum": 35 * 1024**3,
            "mean": 32 * 1024**3,
        }
    summary = {
        "schema_version": 1,
        "sample_count": len(samples),
        "samples_with_errors": 0,
        "gpu": {},
        "vllm": {},
        "memory": memory_summary,
        "modal_function_ids": [function_id],
        "modal_task_ids": [task_id],
        "endpoint_ready_events": [ready],
    }
    (root / "metrics/metric-summary.json").write_text(json.dumps(summary))


class KvTierValidationTest(unittest.TestCase):
    def test_contract_is_fixed_and_bounded(self):
        config = load_kv_tier_validation_config()
        self.assertEqual(config["schema_version"], 2)
        self.assertEqual(config["cpu_offload_bytes"], 24 * 1024**3)
        self.assertEqual(config["modal_memory_bytes"], 44 * 1024**3)
        self.assertNotIn("maximum_memory_peak_bytes", config)
        self.assertEqual(config["replay_orders"], [[1, 2, 3, 4], [4, 3, 2, 1]])
        invalid = json.loads(json.dumps(config))
        invalid["automatic_replacement_of_invalid_lifecycle"] = True
        self.assertTrue(validate_kv_tier_validation_config(invalid))

    def test_complete_exact_lifecycle_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1)
            report = build_report(root)
        self.assertTrue(report["lifecycle_passed"], report["stop_reasons"])
        self.assertEqual(report["complete_replays"], 4)
        self.assertEqual(report["request_count"], 29)
        self.assertTrue(report["checks"]["pre-replay-store-bytes"])

    def test_replay_counter_overshoot_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, load_overshoot=1)
            report = build_report(root)
        self.assertFalse(report["lifecycle_passed"])
        self.assertTrue(report["lifecycle_valid"])
        self.assertIn("complete-replays", report["stop_reasons"])

    def test_telemetry_gap_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, omit_sample_at=82)
            report = build_report(root)
        self.assertTrue(report["lifecycle_passed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, omit_sample_at=82)
            path = root / "metrics/vllm-timeseries.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            rows = [row for row in rows if row["wall_time"] != 83]
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            report = build_report(root)
        self.assertFalse(report["lifecycle_passed"])
        self.assertFalse(report["lifecycle_valid"])
        self.assertIn("telemetry-contiguous", report["stop_reasons"])

    def test_peak_and_process_rss_are_optional_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, memory_peak=None, include_process_rss=False)
            report = build_report(root)
        self.assertTrue(report["lifecycle_passed"], report["stop_reasons"])
        self.assertIsNone(report["cgroup_memory_peak_bytes"])
        self.assertIsNone(report["process_tree_sampled_peak_rss_bytes"])

    def test_exact_hard_memory_limit_is_enforced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, memory_limit=45 * 1024**3)
            report = build_report(root)
        self.assertFalse(report["lifecycle_passed"])
        self.assertIn("hard-memory-limit", report["invalid_reasons"])

    def test_gpu_time_and_app_stop_are_enforced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, gpu_seconds=601)
            report = build_report(root)
        self.assertFalse(report["lifecycle_passed"])
        self.assertIn("gpu-time-cap", report["stop_reasons"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1, app_stop_status=1)
            report = build_report(root)
        self.assertFalse(report["lifecycle_valid"])
        self.assertIn("app-stop", report["invalid_reasons"])

    def test_request_reconciliation_failure_invalidates_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1)
            path = root / "retention-request-results.jsonl"
            path.write_text("\n".join(path.read_text().splitlines()[:-1]) + "\n")
            report = build_report(root)
        self.assertFalse(report["lifecycle_valid"])
        self.assertIn("request-reconciliation", report["invalid_reasons"])

    def test_missing_store_time_invalidates_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1)
            path = root / "metrics/vllm-timeseries.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            for row in rows:
                row["metrics"].pop("vllm:kv_offload_store_time_total")
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            report = build_report(root)
        self.assertFalse(report["lifecycle_valid"])
        self.assertIn("offload-counter-pipeline", report["invalid_reasons"])

    def test_lazy_allocation_failure_series_is_semantic_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1)
            path = root / "metrics/vllm-timeseries.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            for row in rows:
                row["metrics"].pop("vllm:kv_offload_allocation_failure_total", None)
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            report = build_report(root)
        self.assertTrue(report["lifecycle_passed"], report["stop_reasons"])
        self.assertFalse(report["allocation_failure_counter_emitted"])
        self.assertEqual(report["allocation_failures_observed"], 0)

    def test_missing_operation_pipeline_is_not_semantic_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "one"
            _write_lifecycle(root, 1)
            path = root / "metrics/vllm-timeseries.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            for row in rows:
                for family in (
                    "vllm:kv_offload_load_bytes_total",
                    "vllm:kv_offload_load_time_total",
                ):
                    row["metrics"].pop(family, None)
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            report = build_report(root)
        self.assertFalse(report["lifecycle_valid"])
        self.assertIn("offload-counter-pipeline", report["invalid_reasons"])

    def test_aggregate_requires_independent_forward_and_reverse_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "one"
            second = Path(directory) / "two"
            _write_lifecycle(first, 1)
            _write_lifecycle(second, 2)
            build_report(first)
            build_report(second)
            report = build_aggregate([first, second])
        self.assertTrue(report["validation_passed"], report["stop_reasons"])
        self.assertEqual(report["confidence"], "9/10 for the bounded statement")


if __name__ == "__main__":
    unittest.main()
