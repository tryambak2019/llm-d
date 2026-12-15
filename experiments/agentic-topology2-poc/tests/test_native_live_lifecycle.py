from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from stat import S_IMODE
from types import SimpleNamespace
from unittest.mock import Mock, patch

from poc.httpjson import HTTPStatusError
from poc.live_native_substrate_gate import LIVE_CONTRACT
from poc.modal_proxy_run import main as proxy_main
from poc.native_lifecycle_control import (
    FUNCTION_NAME,
    lifecycle_report,
    validate_cleanup,
    validate_deployment,
    validate_runtime_identity,
)
from poc.native_model_canary import (
    CANARY_VALUE,
    evaluate_call,
    run_canary,
    sanitized_failure,
)
from poc.protocol import InferenceResponse, ToolCall


def passing_preflight() -> dict:
    return {
        "stage": "native-responses-zero-gpu-capability-preflight",
        "status": "passed",
        "errors": [],
        "gpu_allocated": False,
        "network_requests_made": False,
        "expected": {
            name: LIVE_CONTRACT[name]
            for name in ("model", "model_revision", "runtime_image")
        }
        | {"native_responses": LIVE_CONTRACT["native_responses"]},
    }


class NativeLiveLifecycleTest(unittest.TestCase):
    def test_deployment_requires_fresh_zero_task_authenticated_function(self):
        endpoint = "https://example.invalid"
        function_info = {
            "app_id": "ap-fresh",
            "object_id": "fu-fresh",
            "name": FUNCTION_NAME,
            "gpus": [["L4", 1]],
            "cpu": 8.0,
            "memory_mib": 45_056,
            "timeout": 900,
            "max_containers": 1,
            "min_containers": None,
            "buffer_containers": None,
            "scaledown_window": LIVE_CONTRACT["scaledown_window_seconds"],
            "secrets": [],
            "web_info": {
                "web_url": endpoint + "/",
                "unauthenticated": False,
            },
        }
        report = validate_deployment(
            [],
            [
                {
                    "app_id": "ap-fresh",
                    "description": "unique-native-app",
                    "state": "deployed",
                    "tasks": "0",
                }
            ],
            [],
            function_info,
            endpoint,
            passing_preflight(),
            "unique-native-app",
        )
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["gpu_allocated"])
        self.assertNotIn(endpoint, json.dumps(report))

        function_info["web_info"]["unauthenticated"] = True
        failed = validate_deployment(
            [],
            [],
            [{"container_id": "running"}],
            function_info,
            endpoint,
            passing_preflight(),
            "unique-native-app",
        )
        self.assertEqual(failed["status"], "failed")
        self.assertIn("authenticated_endpoint", failed["errors"])

    def test_cleanup_requires_zero_tasks_and_containers(self):
        passed = validate_cleanup([], [], "ap-fresh")
        self.assertEqual(passed["status"], "passed")
        pending = validate_cleanup(
            [{"app_id": "ap-fresh", "state": "stopping...", "tasks": "1"}],
            [{"container_id": "running"}],
            "ap-fresh",
        )
        self.assertEqual(pending["status"], "pending")

    def test_canary_accepts_only_exact_state_put(self):
        valid = ToolCall(
            "call-1", "state_put", {"key": "workspace", "value": CANARY_VALUE}
        )
        self.assertEqual(evaluate_call(valid), [])
        invalid = ToolCall("call-2", "state_get", {"key": "workspace"})
        self.assertTrue(evaluate_call(invalid))

    def test_canary_report_does_not_record_secrets_or_response_text(self):
        response = InferenceResponse(
            tool_calls=(
                ToolCall(
                    "call-1",
                    "state_put",
                    {"key": "workspace", "value": CANARY_VALUE},
                ),
            ),
            provider_response_id="response-1",
        )
        environment = {
            "TOPOLOGY2_RESPONSES_BASE_URL": "https://example.invalid",
            "TOPOLOGY2_INFERENCE_MODEL": LIVE_CONTRACT["model"],
            "MODAL_KEY": "local-key",
            "MODAL_SECRET": "local-secret",
        }
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("poc.native_model_canary.NativeResponsesInference") as inference_type,
        ):
            inference_type.return_value.return_value = response
            report = run_canary(passing_preflight())
            constructor = inference_type.call_args.kwargs
        rendered = json.dumps(report)
        self.assertEqual(report["status"], "passed")
        self.assertIsNone(report["failure"])
        self.assertNotIn("local-secret", rendered)
        self.assertNotIn("response-1", rendered)
        self.assertNotIn(CANARY_VALUE, rendered)
        self.assertEqual(constructor["initial_tools"][0]["name"], "state_put")
        self.assertEqual(
            constructor["initial_tool_choice"],
            {"type": "function", "name": "state_put"},
        )
        self.assertEqual(len(constructor["initial_tools"]), 1)
        self.assertEqual(constructor["max_output_tokens"], 256)
        self.assertFalse(constructor["enable_thinking"])

    def test_canary_classifies_value_error_without_recording_its_message(self):
        secret_text = "model-authored-secret"
        environment = {
            "TOPOLOGY2_RESPONSES_BASE_URL": "https://example.invalid",
            "TOPOLOGY2_INFERENCE_MODEL": LIVE_CONTRACT["model"],
            "MODAL_KEY": "local-key",
            "MODAL_SECRET": "local-secret",
        }
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("poc.native_model_canary.NativeResponsesInference") as inference_type,
        ):
            inference_type.return_value.side_effect = ValueError(
                "inference response must contain exactly one tool call: " + secret_text
            )
            report = run_canary(passing_preflight())
        rendered = json.dumps(report)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(
            report["failure"],
            {
                "category": "missing_initial_tool_call",
                "exception_type": "ValueError",
            },
        )
        self.assertNotIn(secret_text, rendered)
        self.assertNotIn("local-secret", rendered)

    def test_canary_records_sanitized_http_status_and_local_only_reason(self):
        environment = {
            "TOPOLOGY2_RESPONSES_BASE_URL": "https://example.invalid",
            "TOPOLOGY2_INFERENCE_MODEL": LIVE_CONTRACT["model"],
            "MODAL_KEY": "local-key",
            "MODAL_SECRET": "local-secret",
        }
        error = HTTPStatusError(
            403,
            {"error": "private provider explanation"},
            reason="Proxy authorization rejected",
            response_headers={
                "X-Modal-Error": "environment not allowed",
                "Set-Cookie": "must-not-be-recorded",
            },
        )
        with tempfile.TemporaryDirectory() as directory:
            diagnostic = Path(directory) / "canary-http-error.local.json"
            with (
                patch.dict(os.environ, environment, clear=True),
                patch(
                    "poc.native_model_canary.NativeResponsesInference"
                ) as inference_type,
            ):
                inference_type.return_value.side_effect = error
                report = run_canary(passing_preflight(), diagnostic)
            local = json.loads(diagnostic.read_text())
            mode = S_IMODE(diagnostic.stat().st_mode)
        rendered = json.dumps(report)
        self.assertEqual(report["failure"]["http_status"], 403)
        self.assertEqual(report["failure"]["category"], "http_status_error")
        self.assertTrue(report["local_http_diagnostic_recorded"])
        self.assertNotIn("private provider explanation", rendered)
        self.assertNotIn("Proxy authorization rejected", rendered)
        self.assertEqual(
            local["response_body"]["error"], "private provider explanation"
        )
        self.assertEqual(local["http_reason"], "Proxy authorization rejected")
        self.assertEqual(
            local["response_headers"]["X-Modal-Error"], "environment not allowed"
        )
        self.assertNotIn("Set-Cookie", local["response_headers"])
        self.assertFalse(local["credentials_recorded"])
        self.assertFalse(local["endpoint_recorded"])
        self.assertEqual(mode, 0o600)

    def test_unknown_value_error_uses_sanitized_fallback(self):
        failure = sanitized_failure(ValueError("sensitive unknown detail"))
        self.assertEqual(
            failure,
            {
                "category": "unclassified_value_error",
                "exception_type": "ValueError",
            },
        )
        self.assertNotIn("sensitive", json.dumps(failure))

    def test_known_value_errors_have_stable_sanitized_categories(self):
        cases = {
            "native response status is not completed: 'incomplete'": (
                "response_not_completed"
            ),
            "function_call arguments are invalid JSON": (
                "function_arguments_invalid_json"
            ),
            "native response must contain exactly one tool call": (
                "multiple_tool_calls"
            ),
            "native response cannot mix tool calls and final text": (
                "mixed_tool_and_final_text"
            ),
            "native response contains neither a tool call nor final text": (
                "empty_response"
            ),
        }
        for message, category in cases.items():
            with self.subTest(category=category):
                self.assertEqual(
                    sanitized_failure(ValueError(message)),
                    {"category": category, "exception_type": "ValueError"},
                )

    def test_lifecycle_report_enforces_all_gates_and_cost_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            records = {
                "deployment-preflight.json": {"status": "passed"},
                "substrate-readiness.json": {"status": "passed"},
                "post-run-substrate-readiness.json": {"status": "passed"},
                "native-substrate-fixture/substrate-causal-gate.json": {
                    "status": "passed",
                    "actor_count": 5,
                },
                "native-model-canary.json": {"status": "passed"},
                "substrate-causal-gate.json": {
                    "status": "passed",
                    "actor_count": 5,
                },
                "cleanup-report.json": {"status": "passed"},
                "runtime-identity.json": {"status": "passed"},
                "gpu-window.json": {
                    "upper_bound_seconds": 120,
                    "watchdog_triggered": False,
                    "app_stop_status": 0,
                },
            }
            for name, value in records.items():
                path = output / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value))
            report = lifecycle_report(output)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["cost"]["estimated_l4_usd"], 0.02664)

    def test_lifecycle_report_fails_without_post_run_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "gpu-window.json").write_text(
                json.dumps(
                    {
                        "upper_bound_seconds": 120,
                        "watchdog_triggered": False,
                        "app_stop_status": 0,
                    }
                )
            )
            report = lifecycle_report(output)
        self.assertEqual(report["status"], "failed")
        self.assertIn("post_run_substrate_readiness", report["errors"])

    def test_runtime_identity_rejects_container_replacement_without_raw_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "modal.log"
            log.write_text(
                "fu-function ta-container-one first\n"
                "fu-function ta-container-two replacement\n"
            )
            report = validate_runtime_identity([log])
        rendered = json.dumps(report)
        self.assertEqual(report["status"], "failed")
        self.assertIn("single_container_identity", report["errors"])
        self.assertNotIn("ta-container-one", rendered)
        self.assertNotIn("fu-function", rendered)

    def test_bounded_runner_checks_authorization_before_modal_calls(self):
        script = (
            Path(__file__).parents[1] / "scripts/run-live-native-bounded.sh"
        ).read_text()
        authorization = script.index("explicit per-run GPU authorization")
        substrate_readiness = script.index("poc.native_substrate_preflight")
        substrate_fixture = script.index('"$root/scripts/run-native-substrate.sh"')
        final_readiness = script.index(
            'run_substrate_readiness "$output_dir/substrate-readiness.json"'
        )
        first_modal_call = script.index('"${modal[@]}" app list')
        canary = script.index("poc.native_model_canary")
        workload = script.index("run-live-native-substrate.sh")
        self.assertLess(authorization, first_modal_call)
        self.assertLess(substrate_readiness, first_modal_call)
        self.assertLess(substrate_fixture, first_modal_call)
        self.assertLess(final_readiness, first_modal_call)
        self.assertLess(canary, workload)
        self.assertIn("trap pre_gpu_cleanup EXIT", script)
        self.assertIn("trap cleanup EXIT", script)
        self.assertIn('app stop "$app_id" --yes', script)
        self.assertIn('sleep "$maximum_gpu_seconds"', script)
        self.assertIn('app_name="$base_app_name-native-$run_id-$$"', script)
        self.assertIn("unique per-run Modal App name already exists", script)
        self.assertIn("serve_topology1_offload_24g_native", script)
        self.assertIn("runtime-identity.json", script)
        self.assertIn("native-model-canary-http-error.local.json", script)
        self.assertIn("post-run-substrate-readiness.json", script)
        self.assertIn('ATE_CLI="$ate_cli"', script)
        self.assertIn('SUBSTRATE_SOURCE_ROOT="$substrate_source"', script)

    def test_live_proxy_token_is_in_memory_and_deleted(self):
        token = SimpleNamespace(token_id="local-token-id", token_secret="local-secret")
        proxy_tokens = Mock()
        proxy_tokens.create.return_value = token
        proxy_tokens.list.side_effect = [[], []]
        workspace = SimpleNamespace(proxy_tokens=proxy_tokens)
        modal = SimpleNamespace(
            Workspace=SimpleNamespace(from_context=lambda: workspace)
        )
        with tempfile.TemporaryDirectory() as directory:
            preflight = Path(directory) / "preflight.json"
            preflight.write_text(json.dumps(passing_preflight()))
            integrated = Path(directory) / "integrated.json"
            integrated.write_text(
                json.dumps(
                    {
                        "stage": "integrated-topology2-pre-gpu-gate",
                        "status": "passed",
                        "gpu_allocated": False,
                    }
                )
            )
            output = Path(directory) / "output"
            arguments = [
                "modal_proxy_run.py",
                "--arm",
                "live-native",
                "--preflight-report",
                str(preflight),
                "--integrated-preflight-report",
                str(integrated),
                "--output-dir",
                str(output),
            ]
            with (
                patch.dict(
                    os.environ,
                    {"TOPOLOGY2_GPU_RUN_AUTHORIZED": ("one-live-native-lifecycle")},
                    clear=True,
                ),
                patch.dict("sys.modules", {"modal": modal}),
                patch("sys.argv", arguments),
                patch("importlib.metadata.version", return_value="1.7.0"),
                patch("subprocess.run") as run,
            ):
                proxy_main()
            audit = json.loads(
                (output / "proxy-token-lifecycle.local.json").read_text()
            )
        command = run.call_args.args[0]
        environment = run.call_args.kwargs["env"]
        self.assertTrue(command[-1].endswith("run-live-native-bounded.sh"))
        self.assertEqual(environment["MODAL_KEY"], "local-token-id")
        self.assertEqual(environment["MODAL_SECRET"], "local-secret")
        self.assertEqual(
            environment["TOPOLOGY2_GPU_RUN_AUTHORIZED"],
            "one-live-native-lifecycle",
        )
        self.assertNotIn("TOPOLOGY2_INFERENCE_URL", environment)
        proxy_tokens.delete.assert_called_once_with("local-token-id")
        self.assertTrue(audit["deletion_verified"])


if __name__ == "__main__":
    unittest.main()
