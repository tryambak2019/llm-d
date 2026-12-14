"""Fail-fast live model tool-selection canary for the bounded lifecycle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .live_native_substrate_gate import load_live_configuration
from .native_inference import NativeResponsesInference

CANARY_VALUE = "native-responses-canary"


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
    except Exception as error:  # noqa: BLE001 - report only the safe error class
        errors = [f"canary request failed: {type(error).__name__}"]
        evidence = {}
    return {
        "schema_version": 1,
        "stage": "live-native-responses-model-selection-canary",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "evidence": evidence,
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
