from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from poc.httpjson import HTTPStatusError
from poc.native_inference import NativeResponsesInference
from poc.protocol import encode_tool_result_prompt


class NativeResponsesInferenceTest(unittest.TestCase):
    def test_native_call_and_durable_continuation_use_responses_protocol(self):
        requests = []

        def respond(method, url, body, **kwargs):
            requests.append((method, url, body, kwargs))
            if len(requests) == 1:
                return 200, {
                    "id": "resp-tool-1",
                    "output": [
                        {
                            "type": "function_call",
                            "call_id": "call-1",
                            "name": "state_put",
                            "arguments": json.dumps(
                                {"key": "workspace", "value": "native"}
                            ),
                        }
                    ],
                }
            return 200, {
                "id": "resp-final-1",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": "Stored natively."}
                        ],
                    }
                ],
            }

        inference = NativeResponsesInference(
            "http://llm-d.example", "Qwen/Qwen3-1.7B", api_key="secret"
        )
        with patch("poc.native_inference.request_json", side_effect=respond):
            selected = inference("tenant", "session", "request-1", "store it")
            completed = inference(
                "tenant",
                "session",
                "request-2",
                encode_tool_result_prompt(
                    {"key": "workspace", "value": "native", "version": 1},
                    selected.tool_calls[0].tool_call_id,
                    selected.provider_response_id,
                ),
            )

        self.assertEqual(selected.provider_response_id, "resp-tool-1")
        self.assertEqual(selected.tool_calls[0].name, "state_put")
        self.assertEqual(completed.final_text, "Stored natively.")
        self.assertEqual(
            requests[0][0:2], ("POST", "http://llm-d.example/v1/responses")
        )
        self.assertEqual(requests[0][2]["tool_choice"], "auto")
        self.assertIs(requests[0][2]["parallel_tool_calls"], False)
        self.assertEqual(requests[0][3]["headers"]["Authorization"], "Bearer secret")
        continuation = requests[1][2]
        self.assertEqual(continuation["previous_response_id"], "resp-tool-1")
        self.assertEqual(continuation["input"][0]["type"], "function_call_output")
        self.assertEqual(continuation["input"][0]["call_id"], "call-1")

    def test_explicit_proxy_headers_are_forwarded_without_bearer_auth(self):
        requests = []

        def respond(method, url, body, **kwargs):
            requests.append((method, url, body, kwargs))
            return 200, {
                "id": "resp-tool-1",
                "output": [
                    {
                        "type": "function_call",
                        "call_id": "call-1",
                        "name": "state_get",
                        "arguments": '{"key":"workspace"}',
                    }
                ],
            }

        inference = NativeResponsesInference(
            "https://example.invalid",
            "model",
            headers={"Modal-Key": "key", "Modal-Secret": "secret"},
        )
        with patch("poc.native_inference.request_json", side_effect=respond):
            inference("tenant", "session", "request", "read it")
        self.assertEqual(
            requests[0][3]["headers"],
            {"Modal-Key": "key", "Modal-Secret": "secret"},
        )

    def test_bearer_and_explicit_headers_are_mutually_exclusive(self):
        with self.assertRaisesRegex(ValueError, "mutually exclusive"):
            NativeResponsesInference(
                "https://example.invalid",
                "model",
                api_key="bearer",
                headers={"Modal-Key": "key"},
            )

    def test_malformed_native_arguments_are_not_reinterpreted_as_text(self):
        inference = NativeResponsesInference("http://llm-d.example", "model")
        payload = {
            "id": "resp-bad",
            "output": [
                {
                    "type": "function_call",
                    "call_id": "call-bad",
                    "name": "state_put",
                    "arguments": "not-json",
                }
            ],
        }
        with (
            patch("poc.native_inference.request_json", return_value=(200, payload)),
            self.assertRaisesRegex(ValueError, "invalid JSON"),
        ):
            inference("tenant", "session", "request", "store it")

    def test_continuation_requires_durable_provider_identity(self):
        inference = NativeResponsesInference("http://llm-d.example", "model")
        prompt = encode_tool_result_prompt(
            {"key": "workspace", "version": 1}, "call-1", None
        )
        with self.assertRaisesRegex(ValueError, "provider_response_id"):
            inference("tenant", "session", "request", prompt)

    def test_mixed_native_text_and_tool_call_is_rejected(self):
        payload = {
            "id": "resp-mixed",
            "output": [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "state_get",
                    "arguments": '{"key":"workspace"}',
                },
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "also text"}],
                },
            ],
        }
        with self.assertRaisesRegex(ValueError, "cannot mix"):
            NativeResponsesInference._parse_response(payload)

    def test_multiple_native_tool_calls_are_rejected(self):
        payload = {
            "id": "resp-multiple",
            "output": [
                {
                    "type": "function_call",
                    "call_id": f"call-{number}",
                    "name": "state_get",
                    "arguments": '{"key":"workspace"}',
                }
                for number in (1, 2)
            ],
        }
        with self.assertRaisesRegex(ValueError, "exactly one tool call"):
            NativeResponsesInference._parse_response(payload)

    def test_initial_response_without_tool_selection_is_rejected(self):
        payload = {
            "id": "resp-text",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "No tool."}],
                }
            ],
        }
        inference = NativeResponsesInference("https://example.invalid", "model")
        with (
            patch("poc.native_inference.request_json", return_value=(200, payload)),
            self.assertRaisesRegex(ValueError, "exactly one tool call"),
        ):
            inference("tenant", "session", "request", "use the tool")

    def test_incomplete_or_truncated_response_is_rejected(self):
        payload = {
            "id": "resp-incomplete",
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [],
        }
        with self.assertRaisesRegex(ValueError, "status is not completed"):
            NativeResponsesInference._parse_response(payload)

    def test_refusal_without_output_text_is_rejected(self):
        payload = {
            "id": "resp-refusal",
            "output": [{"type": "refusal", "refusal": "cannot comply"}],
        }
        with self.assertRaisesRegex(ValueError, "neither a tool call nor final text"):
            NativeResponsesInference._parse_response(payload)

    def test_missing_stored_continuation_response_propagates_status(self):
        inference = NativeResponsesInference("https://example.invalid", "model")
        prompt = encode_tool_result_prompt(
            {"key": "workspace", "version": 1}, "call-1", "resp-missing"
        )
        with (
            patch(
                "poc.native_inference.request_json",
                side_effect=HTTPStatusError(404, {"error": "response not found"}),
            ),
            self.assertRaises(HTTPStatusError) as raised,
        ):
            inference("tenant", "session", "request", prompt)
        self.assertEqual(raised.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
