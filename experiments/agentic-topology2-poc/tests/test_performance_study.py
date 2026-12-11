from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.kv_offload_config import load_kv_offload_config, validate_kv_offload_config
from poc.kv_offload_report import build_report
from poc.kv_offload_study import exact_session_prompt
from poc.kv_screening_config import (
    load_kv_screening_config,
    validate_kv_screening_config,
)
from poc.kv_screening_report import build_report as build_screening_report
from poc.kv_screening_study import balanced_policy_order, session_prompt
from poc.metric_evidence import load_metric_samples, write_evidence
from poc.performance_config import load_performance_config, validate_performance_config
from poc.performance_report import metric_values
from poc.performance_study import Study, make_prompt, percentile
from poc.reliability_config import (
    load_reliability_config,
    validate_reliability_config,
)
from poc.reliability_study import evaluate_points


class PerformanceStudyTest(unittest.TestCase):
    def test_kv_screening_contract_is_balanced_and_bounded(self):
        config = load_kv_screening_config()
        policies = balanced_policy_order(45, config["random_seed"])
        self.assertEqual(
            {policy: policies.count(policy) for policy in set(policies)},
            {
                "no-prefetch": 15,
                "synchronous-prefetch": 15,
                "overlapped-prefetch": 15,
            },
        )
        self.assertLessEqual(
            config["cost"]["maximum_gpu_seconds"] * config["cost"]["l4_usd_per_second"],
            config["cost"]["maximum_gpu_usd"],
        )
        invalid = json.loads(json.dumps(config))
        invalid["cost"]["maximum_gpu_seconds"] = 901
        self.assertTrue(validate_kv_screening_config(invalid))
        first = session_prompt(128, 5, 1)
        second = session_prompt(128, 5, 2)
        self.assertNotEqual(first, second)
        self.assertNotIn(" shared", first)

    def test_kv_screening_report_requires_balanced_causal_evidence(self):
        rows = []
        latency = {
            "no-prefetch": 2.0,
            "synchronous-prefetch": 1.5,
            "overlapped-prefetch": 1.0,
        }
        for policy, policy_latency in latency.items():
            for index in range(30):
                rows.append(
                    {
                        "policy": policy,
                        "idle_bucket_seconds": 5 if index < 15 else 30,
                        "error_type": None,
                        "actual_idle_seconds": 5.0 if index < 15 else 30.0,
                        "replay_schedule_lag_seconds": 0.1,
                        "replay_ttft_seconds": policy_latency / 2,
                        "user_visible_resume_seconds": policy_latency,
                        "prefetch_to_completion_seconds": (
                            policy_latency if policy != "no-prefetch" else None
                        ),
                    }
                )
        study = {
            "model": "Qwen/Qwen3-1.7B",
            "gpu": "L4",
            "elapsed_seconds": 10,
            "resumptions": rows,
        }
        metrics = {
            "sample_count": 10,
            "samples_with_errors": 0,
            "gpu": {
                "utilization_gpu_percent": {"minimum": 0, "maximum": 100, "mean": 80}
            },
            "vllm": {
                "vllm:kv_offload_store_bytes_total": {"minimum": 0, "maximum": 10},
                "vllm:kv_offload_load_bytes_total": {"minimum": 0, "maximum": 5},
                "vllm:kv_offload_cpu_cache_usage_perc": {"minimum": 0, "maximum": 0.1},
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "metrics").mkdir()
            (root / "kv-screening-study.json").write_text(json.dumps(study))
            (root / "metrics/metric-summary.json").write_text(json.dumps(metrics))
            report = build_screening_report(root)
        self.assertTrue(report["gate_passed"])
        self.assertEqual(report["measured_resumptions"], 90)
        self.assertEqual(report["best_user_latency_policy"], "overlapped-prefetch")

    def test_kv_offload_contract_is_bounded_and_prompt_is_exact(self):
        config = load_kv_offload_config()
        self.assertEqual(config["pressure_requests"], 20)
        self.assertGreater(
            config["pressure_requests"] * config["pressure_context_tokens"],
            148_592,
        )
        self.assertEqual(exact_session_prompt(128, 1), exact_session_prompt(128, 1))
        invalid = json.loads(json.dumps(config))
        invalid["pressure_requests"] = 19
        self.assertTrue(validate_kv_offload_config(invalid))

    def test_kv_report_requires_observed_store_and_load(self):
        arm = {
            "repetitions": [
                {"replay_ttft_seconds": 2.0, "resume_wall_seconds": 3.0},
                {"replay_ttft_seconds": 2.1, "resume_wall_seconds": 3.1},
                {"replay_ttft_seconds": 1.9, "resume_wall_seconds": 2.9},
            ]
        }
        offload = {
            "repetitions": [
                {"replay_ttft_seconds": 0.5, "resume_wall_seconds": 4.0},
                {"replay_ttft_seconds": 0.6, "resume_wall_seconds": 4.1},
                {"replay_ttft_seconds": 0.4, "resume_wall_seconds": 3.9},
            ]
        }
        metrics = {"vllm": {}}
        offload_metrics = {
            "vllm": {
                "vllm:kv_offload_store_bytes_total": {"minimum": 0, "maximum": 10},
                "vllm:kv_offload_load_bytes_total": {"minimum": 0, "maximum": 5},
            }
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, summary, metric_summary in (
                ("base", arm, metrics),
                ("offload", offload, offload_metrics),
            ):
                target = root / name
                (target / "metrics").mkdir(parents=True)
                (target / "kv-arm-summary.json").write_text(json.dumps(summary))
                (target / "metrics/metric-summary.json").write_text(
                    json.dumps(metric_summary)
                )
            report = build_report(root / "base", root / "offload")
        self.assertTrue(report["gate_passed"])
        self.assertFalse(report["offload_allocation_failure_counter_emitted"])
        self.assertEqual(report["offload_allocation_failures_observed"], 0)
        self.assertEqual(report["offload_total_resume_wall_median_seconds"], 4.0)

    def test_performance_contract_is_bounded(self):
        config = load_performance_config()
        self.assertEqual(config["gpu"], "L4")
        self.assertEqual(config["lifecycle_repetitions"], 10)
        self.assertLessEqual(
            config["cost"]["maximum_gpu_seconds"] * config["cost"]["l4_usd_per_second"],
            config["cost"]["maximum_incremental_usd"],
        )
        invalid = json.loads(json.dumps(config))
        invalid["cost"]["maximum_gpu_seconds"] = 5000
        self.assertTrue(validate_performance_config(invalid))

    def test_prompt_and_percentile_are_deterministic(self):
        prompt = make_prompt(100, 0.5, "request-1")
        self.assertEqual(prompt.count(" shared"), 50)
        self.assertEqual(percentile([1.0, 2.0, 3.0], 0.5), 2.0)

    def test_discovery_records_no_credentials_or_response_text(self):
        config = load_performance_config()
        response = {
            "http_status": 200,
            "completion_id": "completion",
            "finish_reason": "stop",
            "ttft_seconds": 0.1,
            "latency_seconds": 0.2,
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }
        environment = {
            "MODAL_KEY": "key-do-not-record",
            "MODAL_SECRET": "secret-do-not-record",
            "TOPOLOGY2_INFERENCE_URL": "https://example.modal.run/v1/completions",
        }
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.dict("os.environ", environment, clear=True),
                patch("poc.performance_study.stream_completion", return_value=response),
            ):
                study = Study(Path(directory), config)
                study.discovery()
            rendered = (Path(directory) / "request-results.jsonl").read_text()
        self.assertNotIn("do-not-record", rendered)
        self.assertNotIn("response", rendered)

    def test_metric_log_extraction(self):
        record = {
            "schema_version": 1,
            "event": "topology2_metric_sample",
            "wall_time": 1.0,
            "monotonic_ns": 2,
            "errors": [],
            "gpu": {"utilization_gpu_percent": 50.0},
            "vllm": {"vllm:kv_cache_usage_perc": 0.25},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "modal.log"
            log.write_text("prefix " + json.dumps(record) + "\n")
            self.assertEqual(len(load_metric_samples(log)), 1)
            evidence = write_evidence(log, root / "metrics")
            self.assertEqual(evidence["sample_count"], 1)
            self.assertEqual(
                evidence["gpu"]["utilization_gpu_percent"]["maximum"], 50.0
            )
            self.assertTrue((root / "metrics" / "vllm-timeseries.jsonl").exists())

    def test_counter_delta_excludes_prometheus_created_timestamp(self):
        samples = [
            {
                "metrics": {
                    'vllm:prefix_cache_hits_total{engine="0"}': 10.0,
                    'vllm:prefix_cache_hits_created{engine="0"}': 1_797_000_000.0,
                }
            },
            {
                "metrics": {
                    'vllm:prefix_cache_hits_total{engine="0"}': 42.0,
                    'vllm:prefix_cache_hits_created{engine="0"}': 1_797_000_000.0,
                }
            },
        ]
        self.assertEqual(
            metric_values(samples, "vllm:prefix_cache_hits_total", "delta"), 32.0
        )

    def test_reliability_contract_is_bounded_and_predeclared(self):
        config = load_reliability_config()
        self.assertEqual(config["context_token_target"], 8192)
        self.assertEqual(config["measured_requests_per_point"], 30)
        self.assertEqual(
            [point["concurrency_cap"] for point in config["points"]], [1, 2, 4]
        )
        self.assertLessEqual(
            config["cost"]["maximum_gpu_seconds"] * config["cost"]["l4_usd_per_second"],
            config["cost"]["maximum_incremental_usd"],
        )
        invalid = json.loads(json.dumps(config))
        invalid["measured_requests_per_point"] = 29
        self.assertTrue(validate_reliability_config(invalid))

    def test_reliability_gate_uses_errors_lag_and_serial_ttft(self):
        summaries = [
            {
                "concurrency_cap": 1,
                "error_rate": 0.0,
                "schedule_lag_p95_seconds": 0.1,
                "ttft_p95_seconds": 1.0,
            },
            {
                "concurrency_cap": 2,
                "error_rate": 0.0,
                "schedule_lag_p95_seconds": 0.2,
                "ttft_p95_seconds": 1.9,
            },
            {
                "concurrency_cap": 4,
                "error_rate": 1 / 30,
                "schedule_lag_p95_seconds": 3.0,
                "ttft_p95_seconds": 2.1,
            },
        ]
        decisions = evaluate_points(
            summaries,
            {
                "maximum_error_rate": 0.0,
                "maximum_p95_schedule_lag_seconds": 2.0,
                "maximum_p95_ttft_multiplier": 2.0,
            },
        )
        self.assertTrue(decisions[0]["passed"])
        self.assertTrue(decisions[1]["passed"])
        self.assertEqual(
            decisions[2]["stop_reasons"],
            ["error-rate", "client-schedule-lag", "ttft-slo"],
        )


if __name__ == "__main__":
    unittest.main()
