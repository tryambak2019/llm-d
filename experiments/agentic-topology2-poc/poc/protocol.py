"""Typed inference protocol for the deterministic Topology 2 causal gate."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

TOOL_RESULT_PREFIX = "topology2-tool-result:"


@dataclass(frozen=True)
class ToolCall:
    tool_call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class InferenceResponse:
    final_text: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()


def normalize_response(response: str | InferenceResponse) -> InferenceResponse:
    """Convert the legacy text response without parsing model-authored JSON."""
    if isinstance(response, str):
        return InferenceResponse(final_text=response)
    if not isinstance(response, InferenceResponse):
        raise TypeError("inference must return text or InferenceResponse")
    return response


def require_final_text(response: str | InferenceResponse) -> str:
    normalized = normalize_response(response)
    if normalized.tool_calls or not normalized.final_text:
        raise ValueError("inference response must contain one non-empty final text")
    return normalized.final_text


def require_single_tool_call(response: str | InferenceResponse) -> ToolCall:
    normalized = normalize_response(response)
    if normalized.final_text is not None or len(normalized.tool_calls) != 1:
        raise ValueError("inference response must contain exactly one tool call")
    call = normalized.tool_calls[0]
    if not call.tool_call_id:
        raise ValueError("tool_call_id is required")
    if call.name not in {"state_get", "state_put"}:
        raise ValueError(f"unsupported or unclassified tool: {call.name!r}")
    expected = {"key", "value"} if call.name == "state_put" else {"key"}
    if set(call.arguments) != expected:
        raise ValueError(f"{call.name} arguments must be exactly {sorted(expected)}")
    if not isinstance(call.arguments.get("key"), str) or not call.arguments["key"]:
        raise ValueError("tool arguments require a non-empty string key")
    try:
        json.dumps(call.arguments, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise ValueError("tool arguments must be finite JSON values") from error
    return call


class ScriptedToolInference:
    """Typed stand-in that makes causality deterministic without impersonating an LLM."""

    def __call__(
        self, tenant_id: str, session_id: str, request_id: str, prompt: str
    ) -> InferenceResponse:
        if prompt.startswith(TOOL_RESULT_PREFIX):
            result = json.loads(prompt.removeprefix(TOOL_RESULT_PREFIX))
            return InferenceResponse(
                final_text=f"stored:{session_id}:{result['key']}:{result['version']}"
            )
        suffix = session_id.rsplit("-", 1)[-1]
        return InferenceResponse(
            tool_calls=(
                ToolCall(
                    tool_call_id=f"model-tool-{request_id}",
                    name="state_put",
                    arguments={"key": "workspace", "value": f"value-{suffix}"},
                ),
            )
        )
