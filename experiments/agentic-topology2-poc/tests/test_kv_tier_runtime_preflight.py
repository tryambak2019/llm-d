from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from poc.kv_tier_runtime_preflight import (
    REQUIRED_COUNTERS,
    validate_deployment,
    validate_runtime,
)
from poc.kv_tier_validation_config import load_kv_tier_validation_config


class KvTierRuntimePreflightTest(unittest.TestCase):
    def test_deployment_requires_the_named_functions_endpoint(self):
        endpoint = "https://example--offload.modal.run/v1/completions"
        info = {
            "web_url": "https://example--offload.modal.run",
            "resources": {"gpu": "L4", "memory": 49_152},
        }
        self.assertEqual(validate_deployment(info, endpoint), [])
        self.assertTrue(
            validate_deployment(
                info, "https://example--wrong.modal.run/v1/completions"
            )
        )

    def test_runtime_requires_exact_identity_and_metric_families(self):
        config = load_kv_tier_validation_config()
        ready = {
            "schema_version": 1,
            "event": "topology1_endpoint_ready",
            "image": config["runtime_image"],
            "model": config["model"],
            "model_revision": config["model_revision"],
            "gpu": config["gpu"],
            "inference_hardware": "gpu",
            "kv_mode": "cpu-offload",
            "kv_offload_bytes": config["cpu_offload_bytes"],
            "modal_memory_bytes": config["modal_memory_bytes"],
            "metrics_sample_seconds": config["metrics_sample_seconds"],
            "function_timeout_seconds": config["cost"][
                "maximum_gpu_seconds_per_lifecycle"
            ],
            "runtime_versions": {"vllm": config["vllm_version"]},
            "gpu_identity": {"uuid": "GPU-test"},
            "vllm_command": ["vllm", "OffloadingConnector"],
        }
        metric = {
            "schema_version": 1,
            "event": "topology2_metric_sample",
            "wall_time": 1.0,
            "monotonic_ns": 1,
            "vllm": {name: 0.0 for name in REQUIRED_COUNTERS},
            "gpu": {"memory_used_mib": 1.0},
            "memory": {
                "cgroup_memory_max_bytes": float(config["modal_memory_bytes"])
            },
            "errors": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "modal.log"
            rows = [ready, metric, metric | {"wall_time": 2.0, "monotonic_ns": 2}]
            log.write_text(
                "".join(
                    f"2026-12-12T00:00:00Z fu-test ta-test {json.dumps(row)}\n"
                    for row in rows
                )
            )
            errors, evidence = validate_runtime(log)
        self.assertEqual(errors, [])
        self.assertEqual(evidence["status"], "passed")


if __name__ == "__main__":
    unittest.main()
