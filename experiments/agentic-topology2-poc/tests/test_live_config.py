from __future__ import annotations

import ast
import json
import os
import platform
import resource
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from poc.live_config import DEFAULT_RUNTIME_IMAGE, public_config, validate_config
from poc.substrate_experiment import openai_inference


class LiveConfigTest(unittest.TestCase):
    def test_embedded_modal_config_matches_public_contract(self):
        experiment_root = Path(__file__).parents[1]
        modal_source = (
            experiment_root.parent / "agentic-lifecycle-poc" / "modal_topology1.py"
        )
        module = ast.parse(modal_source.read_text(encoding="utf-8"))
        assignment = next(
            node
            for node in module.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "EMBEDDED_LIVE_CONFIG"
                for target in node.targets
            )
        )
        embedded = ast.literal_eval(assignment.value)
        public = json.loads(
            (experiment_root / "modal-config.json").read_text(encoding="utf-8")
        )
        self.assertEqual(embedded, public)

    def test_modal_adapter_supports_cgroup_v1_and_v2_memory_peaks(self):
        experiment_root = Path(__file__).parents[1]
        modal_source_path = (
            experiment_root.parent / "agentic-lifecycle-poc" / "modal_topology1.py"
        )
        modal_source = modal_source_path.read_text(encoding="utf-8")
        self.assertIn('cgroup_root / "memory.peak"', modal_source)
        self.assertIn('root / "memory.max_usage_in_bytes"', modal_source)
        module = ast.parse(modal_source)
        function = next(
            node
            for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "_cgroup_memory_files"
        )
        namespace = {"Path": Path}
        exec(  # noqa: S102 - execute the repository's extracted helper in isolation
            compile(
                ast.Module(body=[function], type_ignores=[]),
                filename=str(modal_source_path),
                mode="exec",
            ),
            namespace,
        )
        detect = namespace["_cgroup_memory_files"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "cgroup"
            root.mkdir()
            for name in ("memory.current", "memory.max", "memory.peak"):
                (root / name).write_text("1")
            version, files = detect(root, "0::/", "")
            self.assertEqual(version, 2)
            self.assertEqual(files["peak"], root / "memory.peak")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "cgroup"
            root.mkdir()
            for name in ("memory.current", "memory.max"):
                (root / name).write_text("1")
            version, files = detect(root, "0::/", "")
            self.assertEqual(version, 2)
            self.assertNotIn("peak", files)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "cgroup"
            mount = Path(directory) / "memory"
            process_cgroup = mount / "ta-test"
            root.mkdir()
            process_cgroup.mkdir(parents=True)
            for name in (
                "memory.usage_in_bytes",
                "memory.limit_in_bytes",
                "memory.max_usage_in_bytes",
            ):
                (process_cgroup / name).write_text("1")
            mountinfo = f"1 0 0:1 / {mount} rw - cgroup cgroup rw,memory\n"
            version, files = detect(root, "6:memory:/ta-test", mountinfo)
            self.assertEqual(version, 1)
            self.assertEqual(
                files["peak"], process_cgroup / "memory.max_usage_in_bytes"
            )

    def test_modal_runtime_has_distinct_pinned_cpu_and_gpu_images(self):
        repository_root = Path(__file__).parents[3]
        dockerfile = (
            repository_root
            / "experiments"
            / "agentic-lifecycle-poc"
            / "Dockerfile.modal"
        ).read_text(encoding="utf-8")
        workflow = (
            repository_root / ".github" / "workflows" / "agentic-topology2-staged.yaml"
        ).read_text(encoding="utf-8")
        modal_source = (
            repository_root
            / "experiments"
            / "agentic-lifecycle-poc"
            / "modal_topology1.py"
        ).read_text(encoding="utf-8")

        self.assertIn("VLLM_GPU_IMAGE=docker.io/vllm/vllm-openai@sha256:", dockerfile)
        self.assertIn(
            "VLLM_CPU_IMAGE=docker.io/vllm/vllm-openai-cpu@sha256:",
            dockerfile,
        )
        self.assertIn("FROM vllm-gpu AS runtime-gpu", dockerfile)
        self.assertIn("FROM vllm-cpu AS runtime-cpu", dockerfile)
        self.assertIn("target: runtime-gpu", workflow)
        self.assertIn("target: runtime-cpu", workflow)
        self.assertIn("modal-runtime-manifest", workflow)
        self.assertIn('os.environ.get("LLMD_TOPOLOGY1_CPU_IMAGE")', modal_source)
        self.assertIn("def serve_topology1_cpu()", modal_source)
        self.assertIn("KV_TIER_VALIDATION_TIMEOUT_SECONDS = 600", modal_source)
        self.assertIn("timeout=KV_TIER_VALIDATION_TIMEOUT_SECONDS", modal_source)
        self.assertIn("KV_TIER_VALIDATION_MEMORY_MIB = 44 * 1024", modal_source)
        self.assertIn(
            "memory=(KV_TIER_VALIDATION_MEMORY_MIB, KV_TIER_VALIDATION_MEMORY_MIB)",
            modal_source,
        )

    def test_runtime_capability_probe_is_cpu_only_and_redacts_environment(self):
        repository_root = Path(__file__).parents[3]
        modal_source_path = (
            repository_root
            / "experiments"
            / "agentic-lifecycle-poc"
            / "modal_topology1.py"
        )
        modal_source = modal_source_path.read_text(encoding="utf-8")
        script = (
            repository_root
            / "experiments"
            / "agentic-topology2-poc"
            / "scripts"
            / "modal-runtime.sh"
        ).read_text(encoding="utf-8")
        module = ast.parse(modal_source)
        function = next(
            node
            for node in module.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_runtime_capability_evidence"
        )
        namespace = {
            "Any": Any,
            "Path": Path,
            "REGISTRY_IMAGE": "example.invalid/image@sha256:123",
            "_SAFE_RUNTIME_ENVIRONMENT_VALUES": ("MODAL_TASK_ID",),
            "_SENSITIVE_ENVIRONMENT_NAME_FRAGMENTS": (
                "KEY",
                "SECRET",
                "TOKEN",
            ),
            "_safe_file_probe": lambda path: {
                "path": str(path),
                "content": "",
            },
            "_cgroup_mount_points": lambda _mountinfo: [],
            "_cgroup_memory_files": lambda **_kwargs: (_ for _ in ()).throw(
                FileNotFoundError("unavailable")
            ),
            "os": os,
            "platform": platform,
            "resource": resource,
            "time": time,
        }
        exec(  # noqa: S102 - execute the extracted pure helper in isolation
            compile(
                ast.Module(body=[function], type_ignores=[]),
                filename=str(modal_source_path),
                mode="exec",
            ),
            namespace,
        )
        with patch.dict(
            os.environ,
            {
                "MODAL_TASK_ID": "ta-safe",
                "ORDINARY_SETTING": "visible-name-only",
                "API_SECRET": "must-not-appear",
                "ACCESS_TOKEN": "also-must-not-appear",
            },
            clear=True,
        ):
            evidence = namespace["_runtime_capability_evidence"]()

        environment = evidence["environment"]
        self.assertEqual(environment["safe_values"], {"MODAL_TASK_ID": "ta-safe"})
        self.assertIn("ORDINARY_SETTING", environment["visible_names"])
        self.assertNotIn("API_SECRET", environment["visible_names"])
        self.assertNotIn("ACCESS_TOKEN", environment["visible_names"])
        self.assertNotIn("visible-name-only", str(evidence))
        self.assertNotIn("must-not-appear", str(evidence))
        self.assertEqual(evidence["scope"], "CPU-only Modal runtime using the pinned GPU closure image")
        probe_definition = modal_source.split(
            "def probe_runtime_capabilities", 1
        )[0].rsplit("@app.function", 1)[1]
        self.assertIn("cpu=0.125", probe_definition)
        self.assertIn("memory=(512, 512)", probe_definition)
        self.assertNotIn("gpu=", probe_definition)
        self.assertIn("probe-runtime)", script)

    def test_tier_validation_public_config_attests_600_second_timeout(self):
        with patch.dict(
            "os.environ", {"TOPOLOGY2_FUNCTION_TIMEOUT_SECONDS": "600"}, clear=False
        ):
            config = public_config("https://example.modal.run/v1/completions")
        self.assertEqual(config["modal"]["function_timeout_seconds"], 600)

    def test_tier_runner_defines_timeout_before_using_it(self):
        script = (Path(__file__).parents[1] / "scripts" / "modal-runtime.sh").read_text(
            encoding="utf-8"
        )
        tier_branch = script.split("run-kv-tier-validation)", 1)[1]
        definition = tier_branch.index('tier_function_timeout="$(jq')
        preflight_use = tier_branch.index(
            'TOPOLOGY2_FUNCTION_TIMEOUT_SECONDS="$tier_function_timeout"'
        )
        watchdog_use = tier_branch.index('maximum_gpu_seconds="$tier_function_timeout"')
        self.assertLess(definition, preflight_use)
        self.assertLess(definition, watchdog_use)

    def test_cpu_vllm_command_omits_gpu_only_metrics(self):
        experiment_root = Path(__file__).parents[1]
        modal_source_path = (
            experiment_root.parent / "agentic-lifecycle-poc" / "modal_topology1.py"
        )
        module = ast.parse(modal_source_path.read_text(encoding="utf-8"))
        function = next(
            node
            for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "_vllm_command"
        )
        namespace = {
            "json": json,
            "MODEL_DIR": Path("/models/qwen3-1.7b"),
            "MODEL_ID": "Qwen/Qwen3-1.7B",
        }
        exec(  # noqa: S102 - execute the extracted pure helper in isolation
            compile(
                ast.Module(body=[function], type_ignores=[]),
                filename=str(modal_source_path),
                mode="exec",
            ),
            namespace,
        )
        command = namespace["_vllm_command"](include_gpu_metrics=False)
        self.assertNotIn("--kv-cache-metrics", command)
        self.assertNotIn("--enable-mfu-metrics", command)
        self.assertIn("--enable-auto-tool-choice", command)
        self.assertIn("--tool-call-parser=hermes", command)

    def test_public_config_is_pinned_and_contains_no_secret(self):
        with patch.dict(
            "os.environ",
            {"MODAL_KEY": "do-not-record", "MODAL_SECRET": "do-not-record"},
            clear=True,
        ):
            config = public_config("https://example.modal.run/v1/completions")
        rendered = str(config)
        self.assertEqual(config["modal"]["image"], DEFAULT_RUNTIME_IMAGE)
        self.assertNotIn("do-not-record", rendered)
        self.assertFalse(config["rca"]["secrets_recorded"])

    def test_live_preflight_requires_endpoint_and_both_credentials(self):
        with patch.dict("os.environ", {}, clear=True):
            config = public_config()
            errors = validate_config(config, require_live=True)
        self.assertIn("MODAL_KEY and MODAL_SECRET are both required", errors)
        self.assertTrue(any("HTTPS endpoint" in error for error in errors))

    def test_live_preflight_accepts_bounded_configuration(self):
        environment = {
            "MODAL_KEY": "key",
            "MODAL_SECRET": "secret",
            "TOPOLOGY2_INFERENCE_URL": "https://example.modal.run/v1/completions",
        }
        with patch.dict("os.environ", environment, clear=True):
            config = public_config(environment["TOPOLOGY2_INFERENCE_URL"])
            errors = validate_config(config, require_live=True)
        self.assertEqual(errors, [])

    def test_inference_emits_redacted_rca_events(self):
        with tempfile.TemporaryDirectory() as directory:
            event_log = Path(directory) / "events.jsonl"
            response = {
                "id": "completion-1",
                "choices": [{"text": "ok", "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
            with (
                patch.dict("os.environ", {"TOPOLOGY2_EVENT_LOG": str(event_log)}),
                patch(
                    "poc.substrate_experiment.request_json",
                    return_value=(200, response),
                ) as request,
            ):
                infer = openai_inference(
                    "https://example.modal.run/v1/completions",
                    "model",
                    "key",
                    "secret",
                    32,
                    0,
                    180,
                )
                self.assertEqual(infer("tenant", "session", "request", "prompt"), "ok")
            records = event_log.read_text()
            self.assertIn("modal_inference_completed", records)
            self.assertNotIn("secret", records)
            self.assertNotIn("https://", records)
            self.assertEqual(request.call_args.kwargs["timeout"], 180)


if __name__ == "__main__":
    unittest.main()
