"""Fail-fast live model tool-selection canary for the bounded lifecycle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .live_native_substrate_gate import load_live_configuration
from .native_inference import STATE_TOOLS, NativeResponsesInference

CANARY_VALUE = "native-responses-canary"

VALUE_ERROR_CATEGORIES = (
    ("response_not_completed", "native response status is not completed"),
    ("missing_response_id", "native response requires a non-empty id"),
    (
        "function_arguments_not_string",
        "function_call arguments must be a JSON string",
    ),
    ("function_arguments_invalid_json", "function_call arguments are invalid JSON"),
    (
        "function_arguments_not_object",
        "function_call arguments must decode to an object",
    ),
    ("message_content_invalid", "message content must be a list"),
    ("multiple_tool_calls", "native response must contain exactly one tool call"),
    ("mixed_tool_and_final_text", "native response cannot mix tool calls"),
    (
        "empty_response",
        "native response contains neither a tool call nor final text",
    ),
    ("missing_required_field", "native response requires non-empty"),
    (
        "missing_initial_tool_call",
        "inference response must contain exactly one tool call",
    ),
    ("missing_tool_call_id", "tool_call_id is required"),
    ("unsupported_tool", "unsupported or unclassified tool"),
    ("invalid_tool_arguments", "arguments must be exactly"),
    ("invalid_tool_key", "tool arguments require a non-empty string key"),
    ("non_finite_tool_arguments", "tool arguments must be finite JSON values"),
)


def sanitized_failure(error: Exception) -> dict[str, str]:
    """Classify failures without retaining exception or model-authored text."""
    if not isinstance(error, ValueError):
        return {
            "category": "request_or_runtime_error",
            "exception_type": type(error).__name__,
        }
    message = str(error)
    for category, marker in VALUE_ERROR_CATEGORIES:
        if marker in message:
            return {"category": category, "exception_type": "ValueError"}
    return {
        "category": "unclassified_value_error",
        "exception_type": "ValueError",
    }


def evaluate_call(call: Any) -> list[str]:
    errors = []
    if call.name != "state_put":
        errors.append("canary selected the wrong tool")
    if call.arguments != {"key": "workspace", "value": CANARY_VALUE}:
        errors.append("canary returned unexpected arguments")
    return errors


def run_canary(preflight_report: dict[str, Any]) -> dict[str, Any]:
    configuration = load_live_configuration(os.environ, preflight_report)
    inference = NativeResponsesInference(
        configuration.base_url,
        configuration.model,
        headers=configuration.headers,
        timeout=configuration.timeout_seconds,
        max_output_tokens=configuration.max_output_tokens,
        initial_tools=[STATE_TOOLS[0]],
        initial_tool_choice={"type": "function", "name": "state_put"},
        enable_thinking=configuration.enable_thinking,
        temperature=configuration.temperature,
        top_p=configuration.top_p,
        top_k=configuration.top_k,
        seed=configuration.seed,
    )
    try:
        response = inference(
            "canary-tenant",
            "canary-session",
            "canary-request",
            "Call state_put exactly once with key 'workspace' and value "
            f"'{CANARY_VALUE}'. Do not answer before calling it.",
        )
        call = response.tool_calls[0]
        errors = evaluate_call(call)
        evidence = {
            "provider_response_id_sha256": hashlib.sha256(
                str(response.provider_response_id).encode("utf-8")
            ).hexdigest(),
            "tool_call_id_sha256": hashlib.sha256(
                call.tool_call_id.encode("utf-8")
            ).hexdigest(),
            "tool_name": call.name,
            "argument_keys": sorted(call.arguments),
        }
        failure = None
    except Exception as error:  # noqa: BLE001 - report only the safe error class
        errors = [f"canary request failed: {type(error).__name__}"]
        evidence = {}
        failure = sanitized_failure(error)
    return {
        "schema_version": 1,
        "stage": "live-native-responses-model-selection-canary",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "evidence": evidence,
        "failure": failure,
        "request_count": 1,
        "actor_effects": 0,
        "credentials_recorded": False,
        "endpoint_recorded": False,
        "prompt_or_response_text_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    preflight_report = json.loads(args.preflight_report.read_text(encoding="utf-8"))
    report = run_canary(preflight_report)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
