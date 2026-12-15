"""Offline capability gate for the live native Responses lifecycle."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from pathlib import Path
from typing import Any

EXPERIMENT_ROOT = Path(__file__).parents[1]
RUNTIME_SOURCE = EXPERIMENT_ROOT.parent / "agentic-lifecycle-poc" / "modal_topology1.py"
BOUNDED_RUNNER = EXPERIMENT_ROOT / "scripts/run-live-native-bounded.sh"
PINNED_VLLM_VERSION = "0.31.0"
PINNED_VLLM_TAG = f"v{PINNED_VLLM_VERSION}"
PINNED_VLLM_REVISION = "db9527a46873454610df6dbedf79a36d6bf1a7f6"
REQUIRED_VLLM_FLAGS = (
    "--enable-auto-tool-choice",
    "--tool-call-parser=hermes",
    "--reasoning-parser=qwen3",
)
PUBLISHED_RUNTIME_REPORTS = (
    EXPERIMENT_ROOT / "evidence/kv-tier-schema2/lifecycle-1-report.json",
    EXPERIMENT_ROOT / "evidence/kv-tier-schema2/lifecycle-2-report.json",
)


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"expected a JSON object: {path.name}")
    return value


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return completed.stdout


def _tag_file(repo: Path, path: str) -> str:
    return _git(repo, "show", f"{PINNED_VLLM_TAG}:{path}")


def _runtime_capabilities(path: Path) -> dict[str, bool]:
    source = path.read_text(encoding="utf-8")
    module = ast.parse(source)
    command_function = next(
        (
            node
            for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "_vllm_command"
        ),
        None,
    )
    command_literals = set()
    if command_function is not None:
        command_literals = {
            node.value
            for node in ast.walk(command_function)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
    store_assignments = [
        node
        for node in ast.walk(module)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and node.value.value == "1"
        and any(
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Attribute)
            and isinstance(target.value.value, ast.Name)
            and target.value.value.id == "os"
            and target.value.attr == "environ"
            and isinstance(target.slice, ast.Constant)
            and target.slice.value == "VLLM_ENABLE_RESPONSES_API_STORE"
            for target in node.targets
        )
    ]
    return {
        "runtime_command_declared": command_function is not None,
        "auto_tool_choice_enabled": "--enable-auto-tool-choice" in command_literals,
        "hermes_tool_parser_enabled": "--tool-call-parser=hermes" in command_literals,
        "qwen3_reasoning_parser_enabled": "--reasoning-parser=qwen3"
        in command_literals,
        "responses_store_enabled": len(store_assignments) == 1,
        "dedicated_native_function_present": any(
            isinstance(node, ast.FunctionDef)
            and node.name == "serve_topology1_offload_24g_native"
            for node in module.body
        ),
        "runtime_accepts_unique_app_name": "TOPOLOGY2_MODAL_APP_NAME" in source,
    }


def _published_runtime_capabilities(
    live_contract: dict[str, Any],
) -> dict[str, bool]:
    reports = [_load_json(path) for path in PUBLISHED_RUNTIME_REPORTS]
    identities = {
        (
            report.get("contract", {}).get("runtime_image"),
            report.get("contract", {}).get("model"),
            report.get("contract", {}).get("model_revision"),
            report.get("contract", {}).get("runtime_versions", {}).get("vllm"),
        )
        for report in reports
    }
    expected_identity = {
        (
            live_contract.get("runtime_image"),
            live_contract.get("model"),
            live_contract.get("model_revision"),
            PINNED_VLLM_VERSION,
        )
    }
    return {
        "two_published_runtime_attestations": len(reports) == 2,
        "published_runtime_attestations_passed": all(
            report.get("result", {}).get("lifecycle_valid") is True
            and report.get("result", {}).get("lifecycle_passed") is True
            and report.get("result", {}).get("runtime_contract_passed") is True
            for report in reports
        ),
        "published_runtime_identity_matches": identities == expected_identity,
    }


def _adapter_capabilities(live_contract: dict[str, Any]) -> dict[str, bool]:
    source = (EXPERIMENT_ROOT / "poc/native_inference.py").read_text(encoding="utf-8")
    native = live_contract.get("native_responses") or {}
    return {
        "adapter_uses_responses_route": ' + "/v1/responses"' in source,
        "adapter_disables_parallel_tool_calls": '"parallel_tool_calls": False'
        in source,
        "adapter_requests_response_storage": '"store": True' in source,
        "adapter_uses_previous_response_id": '"previous_response_id"' in source,
        "adapter_uses_function_call_output": '"type": "function_call_output"' in source,
        "adapter_requires_initial_tool_call": 'initial_tool_choice: str | dict[str, str] = "required"'
        in source,
        "adapter_uses_strict_tools": source.count('"strict": True') == 2,
        "adapter_disables_thinking": '"enable_thinking": enable_thinking' in source
        and native.get("enable_thinking") is False,
        "native_output_budget_sufficient": isinstance(
            native.get("max_output_tokens"), int
        )
        and native["max_output_tokens"] >= 128,
        "native_sampling_contract_complete": native
        == {
            "enable_thinking": False,
            "max_output_tokens": 256,
            "seed": 0,
            "temperature": 0.7,
            "top_k": 20,
            "top_p": 0.8,
        },
    }


def _bounded_runner_capabilities() -> dict[str, bool]:
    source = BOUNDED_RUNNER.read_text(encoding="utf-8")
    deploy = source.index('"$root/scripts/modal-runtime.sh" deploy')
    armed = source.index("deployment_started=1", source.index("app list --json"))
    first_modal = source.index('"${modal[@]}" app list')
    fixture = source.index('"$root/scripts/run-native-substrate.sh"')
    final_readiness = source.index(
        'run_substrate_readiness "$output_dir/substrate-readiness.json"'
    )
    return {
        "runner_uses_unique_app_name": 'app_name="$base_app_name-native-$run_id-$$"'
        in source,
        "runner_checks_name_before_deploy": "unique per-run Modal App name already exists"
        in source,
        "cleanup_armed_before_deploy": armed < deploy,
        "runtime_replacement_gate_present": "runtime-identity.json" in source,
        "real_substrate_fixture_before_modal": fixture < first_modal,
        "final_substrate_readiness_before_modal": final_readiness < first_modal,
    }


def evaluate(
    vllm_source: Path, runtime_source: Path = RUNTIME_SOURCE
) -> dict[str, Any]:
    """Return a secret-free report without importing or starting either runtime."""
    errors: list[str] = []
    checks: dict[str, bool] = {}
    kv_contract = _load_json(EXPERIMENT_ROOT / "kv-tier-validation-config.json")
    live_contract = _load_json(EXPERIMENT_ROOT / "modal-config.json")

    try:
        revision = _git(
            vllm_source, "rev-parse", f"{PINNED_VLLM_TAG}^{{commit}}"
        ).strip()
        responses_router = _tag_file(
            vllm_source, "vllm/entrypoints/openai/responses/api_router.py"
        )
        responses_serving = _tag_file(
            vllm_source, "vllm/entrypoints/openai/responses/serving.py"
        )
        responses_protocol = _tag_file(
            vllm_source, "vllm/entrypoints/openai/responses/protocol.py"
        )
        responses_function_tests = _tag_file(
            vllm_source,
            "tests/entrypoints/openai/responses/test_function_call.py",
        )
        tool_parsers = _tag_file(vllm_source, "vllm/tool_parsers/__init__.py")
        reasoning_parsers = _tag_file(vllm_source, "vllm/reasoning/__init__.py")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        revision = ""
        responses_router = responses_serving = responses_protocol = ""
        responses_function_tests = tool_parsers = reasoning_parsers = ""
        errors.append(f"unable to inspect pinned vLLM source: {type(error).__name__}")

    checks.update(
        {
            "vllm_revision_pinned": revision == PINNED_VLLM_REVISION,
            "responses_route_registered": '"/v1/responses"' in responses_router,
            "previous_response_id_supported": "previous_response_id"
            in responses_serving,
            "responses_store_capability_present": (
                "VLLM_ENABLE_RESPONSES_API_STORE" in responses_serving
            ),
            "responses_required_tool_choice_supported": 'tool_choice="required"'
            in responses_function_tests,
            "responses_named_tool_choice_supported": (
                'tool_choice={"type": "function", "name": "get_weather"}'
                in responses_function_tests
            ),
            "responses_chat_template_kwargs_supported": "chat_template_kwargs"
            in responses_protocol,
            "pinned_qwen3_low_token_incomplete_test_present": (
                "Qwen/Qwen3-1.7B" in responses_function_tests
                and "test_max_tokens_with_tool_choice_required"
                in responses_function_tests
                and "max_output_tokens=10" in responses_function_tests
            ),
            "hermes_parser_present": '"hermes"' in tool_parsers,
            "qwen3_reasoning_parser_present": 'name="qwen3"' in reasoning_parsers,
            "contract_vllm_version_pinned": (
                kv_contract.get("vllm_version") == PINNED_VLLM_VERSION
            ),
            "contracts_use_same_model": (
                kv_contract.get("model") == live_contract.get("model")
                and kv_contract.get("model_revision")
                == live_contract.get("model_revision")
            ),
            "runtime_image_is_immutable": "@sha256:"
            in str(live_contract.get("runtime_image", "")),
            "single_container_contract": (
                live_contract.get("max_containers") == 1
                and live_contract.get("min_containers") == 0
                and live_contract.get("buffer_containers") == 0
            ),
            "proxy_auth_required": live_contract.get("proxy_auth_required") is True,
            "continuation_window_positive": (
                isinstance(live_contract.get("scaledown_window_seconds"), int)
                and live_contract["scaledown_window_seconds"] > 0
            ),
            "function_timeout_exceeds_gpu_watchdog": (
                isinstance(live_contract.get("function_timeout_seconds"), int)
                and isinstance(
                    kv_contract.get("cost", {}).get(
                        "maximum_gpu_seconds_per_lifecycle"
                    ),
                    int,
                )
                and live_contract["function_timeout_seconds"]
                > kv_contract["cost"]["maximum_gpu_seconds_per_lifecycle"]
            ),
        }
    )
    try:
        checks.update(_runtime_capabilities(runtime_source))
    except (OSError, SyntaxError, ValueError) as error:
        errors.append(f"unable to inspect runtime source: {type(error).__name__}")
    try:
        checks.update(_published_runtime_capabilities(live_contract))
        checks.update(_adapter_capabilities(live_contract))
        checks.update(_bounded_runner_capabilities())
    except (OSError, TypeError, ValueError) as error:
        errors.append(
            f"unable to inspect published capability evidence: {type(error).__name__}"
        )

    errors.extend(name for name, passed in checks.items() if not passed)
    return {
        "schema_version": 1,
        "stage": "native-responses-zero-gpu-capability-preflight",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "expected": {
            "model": live_contract.get("model"),
            "model_revision": live_contract.get("model_revision"),
            "runtime_image": live_contract.get("runtime_image"),
            "vllm_version": PINNED_VLLM_VERSION,
            "vllm_revision": PINNED_VLLM_REVISION,
            "required_vllm_flags": list(REQUIRED_VLLM_FLAGS),
            "responses_store_environment": "VLLM_ENABLE_RESPONSES_API_STORE=1",
            "native_responses": live_contract.get("native_responses"),
        },
        "observed": {"vllm_revision": revision},
        "gpu_allocated": False,
        "network_requests_made": False,
        "credentials_recorded": False,
        "endpoint_recorded": False,
        "prompt_or_response_text_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vllm-source", type=Path, required=True)
    parser.add_argument("--runtime-source", type=Path, default=RUNTIME_SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.vllm_source, args.runtime_source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
