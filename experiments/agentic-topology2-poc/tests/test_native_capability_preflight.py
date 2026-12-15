from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.native_capability_preflight import PINNED_VLLM_REVISION, evaluate

RUNTIME_SOURCE = """
import os

APP_NAME = os.environ.get("TOPOLOGY2_MODAL_APP_NAME", "test-app")

def _vllm_command():
    return [
        "vllm", "serve", "--enable-auto-tool-choice",
        "--tool-call-parser=hermes", "--reasoning-parser=qwen3",
    ]

def serve_topology1_offload_24g_native():
    os.environ["VLLM_ENABLE_RESPONSES_API_STORE"] = "1"
"""


def fake_git(_repo: Path, *args: str) -> str:
    joined = " ".join(args)
    if args[0] == "rev-parse":
        return PINNED_VLLM_REVISION + "\n"
    if "api_router.py" in joined:
        return '@router.post("/v1/responses")\n'
    if "responses/serving.py" in joined:
        return "previous_response_id VLLM_ENABLE_RESPONSES_API_STORE\n"
    if "responses/protocol.py" in joined:
        return "chat_template_kwargs\n"
    if "test_function_call.py" in joined:
        return """
MODEL_NAME = "Qwen/Qwen3-1.7B"
tool_choice="required"
tool_choice={"type": "function", "name": "get_weather"}
def test_max_tokens_with_tool_choice_required():
    max_output_tokens=10
"""
    if "tool_parsers/__init__.py" in joined:
        return 'PARSERS = {"hermes": object()}\n'
    if "reasoning/__init__.py" in joined:
        return 'register(name="qwen3")\n'
    raise AssertionError(args)


class NativeCapabilityPreflightTest(unittest.TestCase):
    def test_passing_report_is_machine_readable_and_secret_free(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime.py"
            runtime.write_text(RUNTIME_SOURCE)
            with patch("poc.native_capability_preflight._git", side_effect=fake_git):
                report = evaluate(Path(directory), runtime)
        rendered = json.dumps(report)
        self.assertEqual(report["status"], "passed")
        self.assertTrue(report["checks"]["responses_store_enabled"])
        self.assertTrue(report["checks"]["native_output_budget_sufficient"])
        self.assertTrue(report["checks"]["cleanup_armed_before_deploy"])
        self.assertFalse(report["gpu_allocated"])
        self.assertFalse(report["network_requests_made"])
        self.assertNotIn("MODAL_KEY", rendered)
        self.assertNotIn("MODAL_SECRET", rendered)

    def test_missing_response_store_configuration_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime.py"
            runtime.write_text(
                RUNTIME_SOURCE.replace(
                    'os.environ["VLLM_ENABLE_RESPONSES_API_STORE"] = "1"', "pass"
                )
            )
            with patch("poc.native_capability_preflight._git", side_effect=fake_git):
                report = evaluate(Path(directory), runtime)
        self.assertEqual(report["status"], "failed")
        self.assertIn("responses_store_enabled", report["errors"])


if __name__ == "__main__":
    unittest.main()
