"""Strict adapter for native OpenAI Responses API tool calls."""

from __future__ import annotations

import json
from typing import Any

from .httpjson import request_json
from .protocol import (
    TOOL_RESULT_PREFIX,
    InferenceResponse,
    ToolCall,
    decode_tool_result_prompt,
    require_final_text,
    require_single_tool_call,
)

STATE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "state_put",
        "description": "Durably store one value in the session actor.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["key", "value"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "state_get",
        "description": "Read one value from the session actor.",
        "parameters": {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


class NativeResponsesInference:
    """Use provider-native structured calls; never parse calls from model text."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 120,
        max_output_tokens: int = 256,
        initial_tools: list[dict[str, Any]] | None = None,
        initial_tool_choice: str | dict[str, str] = "required",
        enable_thinking: bool = False,
        temperature: float = 0.7,
        top_p: float = 0.8,
        top_k: int = 20,
        seed: int = 0,
    ) -> None:
        if not base_url or not model:
            raise ValueError("base_url and model are required")
        if api_key is not None and headers:
            raise ValueError("api_key and explicit headers are mutually exclusive")
        if headers and any(not name or not value for name, value in headers.items()):
            raise ValueError("explicit header names and values must be non-empty")
        self._url = base_url.rstrip("/") + "/v1/responses"
        self._model = model
        self._timeout = timeout
        self._max_output_tokens = max_output_tokens
        self._initial_tools = json.loads(json.dumps(initial_tools or STATE_TOOLS))
        self._initial_tool_choice = initial_tool_choice
        self._sampling = {
            "chat_template_kwargs": {"enable_thinking": enable_thinking},
            "temperature": temperature,
            "top_p": top_p,
            "top_k": top_k,
            "seed": seed,
        }
        self._headers = dict(headers or {})
        if api_key is not None:
            self._headers["Authorization"] = f"Bearer {api_key}"

    def __call__(
        self, tenant_id: str, session_id: str, request_id: str, prompt: str
    ) -> InferenceResponse:
        del tenant_id, session_id
        if prompt.startswith(TOOL_RESULT_PREFIX):
            continuation = decode_tool_result_prompt(prompt)
            response_id = continuation["provider_response_id"]
            call_id = continuation["tool_call_id"]
            if not isinstance(response_id, str) or not response_id:
                raise ValueError("native continuation requires provider_response_id")
            if not isinstance(call_id, str) or not call_id:
                raise ValueError("native continuation requires tool_call_id")
            body: dict[str, Any] = {
                "model": self._model,
                "previous_response_id": response_id,
                "input": [
                    {
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": json.dumps(
                            continuation["tool_result"],
                            allow_nan=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    }
                ],
                "store": True,
                "max_output_tokens": self._max_output_tokens,
                **self._sampling,
            }
        else:
            body = {
                "model": self._model,
                "input": prompt,
                "tools": self._initial_tools,
                "tool_choice": self._initial_tool_choice,
                "parallel_tool_calls": False,
                "store": True,
                "max_output_tokens": self._max_output_tokens,
                **self._sampling,
            }
        body["metadata"] = {"external_request_id": request_id}
        _, payload = request_json(
            "POST",
            self._url,
            body,
            timeout=self._timeout,
            headers=self._headers,
        )
        response = self._parse_response(payload)
        if prompt.startswith(TOOL_RESULT_PREFIX):
            require_final_text(response)
        else:
            require_single_tool_call(response)
        return response

    @staticmethod
    def _parse_response(payload: dict[str, Any]) -> InferenceResponse:
        status = payload.get("status")
        if status is not None and status != "completed":
            raise ValueError(f"native response status is not completed: {status!r}")
        response_id = payload.get("id")
        output = payload.get("output")
        if not isinstance(response_id, str) or not response_id:
            raise ValueError("native response requires a non-empty id")
        if not isinstance(output, list):
            raise TypeError("native response output must be a list")

        calls: list[ToolCall] = []
        text_parts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                raise TypeError("native response output items must be objects")
            item_type = item.get("type")
            if item_type == "function_call":
                arguments = item.get("arguments")
                if not isinstance(arguments, str):
                    raise ValueError("function_call arguments must be a JSON string")
                try:
                    decoded = json.loads(arguments)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        "function_call arguments are invalid JSON"
                    ) from error
                if not isinstance(decoded, dict):
                    raise ValueError("function_call arguments must decode to an object")
                calls.append(
                    ToolCall(
                        tool_call_id=_required_string(item, "call_id"),
                        name=_required_string(item, "name"),
                        arguments=decoded,
                    )
                )
            elif item_type == "message":
                content = item.get("content")
                if not isinstance(content, list):
                    raise ValueError("message content must be a list")
                for part in content:
                    if not isinstance(part, dict):
                        raise TypeError("message content items must be objects")
                    if part.get("type") == "output_text":
                        text_parts.append(_required_string(part, "text"))

        final_text = "".join(text_parts) or None
        if len(calls) > 1:
            raise ValueError("native response must contain exactly one tool call")
        if calls and final_text is not None:
            raise ValueError("native response cannot mix tool calls and final text")
        if not calls and final_text is None:
            raise ValueError(
                "native response contains neither a tool call nor final text"
            )
        return InferenceResponse(
            final_text=final_text,
            tool_calls=tuple(calls),
            provider_response_id=response_id,
        )


def _required_string(value: dict[str, Any], field: str) -> str:
    result = value.get(field)
    if not isinstance(result, str) or not result:
        raise ValueError(f"native response requires non-empty {field}")
    return result
