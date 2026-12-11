from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.metric_evidence import load_metric_samples, write_evidence
from poc.performance_config import load_performance_config, validate_performance_config
from poc.performance_report import metric_values
from poc.performance_study import Study, make_prompt, percentile


class PerformanceStudyTest(unittest.TestCase):
    def test_performance_contract_is_bounded(self):
        config = load_performance_config()
        self.assertEqual(config["gpu"], "L4")
        self.assertEqual(config["lifecycle_repetitions"], 10)
        self.assertLessEqual(
            config["cost"]["maximum_gpu_seconds"]
            * config["cost"]["l4_usd_per_second"],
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


if __name__ == "__main__":
    unittest.main()
