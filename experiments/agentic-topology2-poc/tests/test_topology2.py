from __future__ import annotations

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from poc.external_loop import (
    ExternalLoop,
    InjectedExternalLoopCrash,
    SessionClosed,
    StaleMapping,
    UnknownSession,
)
from poc.httpjson import HTTPStatusError, request_json
from poc.protocol import InferenceResponse, ScriptedToolInference, ToolCall
from poc.tool_actor import ToolActorService, make_server


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class PlainErrorHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(503)
        self.end_headers()
        self.wfile.write(b"actor is resuming")

    def log_message(self, format, *args):
        return


class Topology2ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.actor_database = str(root / "actor.sqlite")
        self.loop_database = str(root / "loop.sqlite")
        self.actor = ToolActorService(
            self.actor_database,
            "tenant-a",
            "session-1",
            "actor-1",
            "uid-1",
            1,
        )
        self.actor_context = RunningServer(make_server("127.0.0.1", 0, self.actor))
        self.actor_url = self.actor_context.__enter__()
        self.loop = ExternalLoop(self.loop_database)
        self.loop.register_session(
            "tenant-a", "session-1", "actor-1", "uid-1", 1, self.actor_url
        )

    def tearDown(self):
        self.loop.close()
        self.actor_context.__exit__(None, None, None)
        self.actor.close()
        self.tempdir.cleanup()

    def tool(
        self,
        tool_call_id: str,
        tool_name: str = "state_put",
        arguments=None,
        **kwargs,
    ):
        return self.loop.execute_tool(
            "tenant-a",
            "session-1",
            "turn-1",
            tool_call_id,
            tool_name,
            arguments or {"key": "counter", "value": 1},
            **kwargs,
        )

    def restart_actor(self):
        self.actor_context.__exit__(None, None, None)
        self.actor.close()
        self.actor = ToolActorService(
            self.actor_database,
            "tenant-a",
            "session-1",
            "actor-1",
            "uid-1",
            1,
        )
        self.actor_context = RunningServer(make_server("127.0.0.1", 0, self.actor))
        self.actor_url = self.actor_context.__enter__()
        self.loop.register_session(
            "tenant-a", "session-1", "actor-1", "uid-1", 1, self.actor_url
        )

    def test_qa_and_history_never_contact_actor(self):
        completed = self.loop.run_qa("tenant-a", "session-1", "hello", "qa-1")
        history = self.loop.read_history("tenant-a", "session-1")
        self.assertIn("deterministic:tenant-a:session-1", completed["output"])
        self.assertEqual([item["role"] for item in history], ["user", "assistant"])
        self.assertEqual(
            self.actor.operation_counts(),
            {"operations": 0, "effects": 0, "attempts": 0},
        )

    def test_model_tool_call_causes_dispatch_and_continuation(self):
        self.loop.close()
        self.loop = ExternalLoop(self.loop_database, ScriptedToolInference())
        self.loop.register_session(
            "tenant-a", "session-1", "actor-1", "uid-1", 1, self.actor_url
        )
        result = self.loop.run_tool_turn(
            "tenant-a", "session-1", "store this", "causal-turn"
        )
        history = self.loop.read_history("tenant-a", "session-1")
        self.assertEqual(
            [item["role"] for item in history],
            ["user", "assistant_tool_call", "tool", "assistant"],
        )
        self.assertEqual(result["tool_result"]["value"], "value-1")
        self.assertTrue(result["output"].startswith("stored:session-1"))
        self.assertEqual(self.actor.operation_counts()["effects"], 1)

    def test_malformed_model_tool_call_is_rejected_before_dispatch(self):
        def malformed(*_):
            return InferenceResponse(
                tool_calls=(ToolCall("bad", "state_put", {"key": "only"}),)
            )

        self.loop.close()
        self.loop = ExternalLoop(self.loop_database, malformed)
        self.loop.register_session(
            "tenant-a", "session-1", "actor-1", "uid-1", 1, self.actor_url
        )
        with self.assertRaises(ValueError):
            self.loop.run_tool_turn(
                "tenant-a", "session-1", "malformed", "invalid-turn"
            )
        self.assertEqual(self.actor.operation_counts()["attempts"], 0)

    def test_stale_session_epoch_is_rejected_before_dispatch(self):
        with self.assertRaises(StaleMapping):
            self.tool("put-epoch", expected_session_epoch=0)
        self.assertEqual(self.actor.operation_counts()["attempts"], 0)

    def test_tool_result_survives_external_loop_restart_before_continuation(self):
        self.loop.close()
        self.loop = ExternalLoop(self.loop_database, ScriptedToolInference())
        self.loop.register_session(
            "tenant-a", "session-1", "actor-1", "uid-1", 1, self.actor_url
        )
        with self.assertRaises(InjectedExternalLoopCrash):
            self.loop.run_tool_turn(
                "tenant-a",
                "session-1",
                "store this",
                "restart-turn",
                interrupt_after_tool_result=True,
            )
        self.assertEqual(
            self.loop.read_turn("tenant-a", "session-1", "restart-turn")["status"],
            "tool_result_committed",
        )
        self.assertEqual(self.actor.operation_counts()["effects"], 1)
        self.loop.close()
        self.loop = ExternalLoop(self.loop_database, ScriptedToolInference())
        resumed = self.loop.resume_tool_turn("tenant-a", "session-1", "restart-turn")
        history = self.loop.read_history("tenant-a", "session-1")
        self.assertTrue(resumed["output"].startswith("stored:session-1"))
        self.assertEqual(
            [item["role"] for item in history],
            ["user", "assistant_tool_call", "tool", "assistant"],
        )
        self.assertEqual(
            self.loop.read_turn("tenant-a", "session-1", "restart-turn")["status"],
            "completed",
        )
        self.assertEqual(self.actor.operation_counts()["effects"], 1)

    def test_provider_response_id_survives_restart_for_continuation(self):
        prompts = []

        def native_shaped(*args):
            prompt = args[-1]
            prompts.append(prompt)
            if prompt.startswith("topology2-tool-result:"):
                return InferenceResponse(final_text="native continuation complete")
            return InferenceResponse(
                tool_calls=(
                    ToolCall(
                        "native-call-1",
                        "state_put",
                        {"key": "workspace", "value": "native"},
                    ),
                ),
                provider_response_id="native-response-1",
            )

        self.loop.close()
        self.loop = ExternalLoop(self.loop_database, native_shaped)
        self.loop.register_session(
            "tenant-a", "session-1", "actor-1", "uid-1", 1, self.actor_url
        )
        with self.assertRaises(InjectedExternalLoopCrash):
            self.loop.run_tool_turn(
                "tenant-a",
                "session-1",
                "store natively",
                "native-restart-turn",
                interrupt_after_tool_result=True,
            )
        record = self.loop.read_turn(
            "tenant-a", "session-1", "native-restart-turn"
        )
        self.assertEqual(record["provider_response_id"], "native-response-1")

        self.loop.close()
        self.loop = ExternalLoop(self.loop_database, native_shaped)
        result = self.loop.resume_tool_turn(
            "tenant-a", "session-1", "native-restart-turn"
        )
        continuation = json.loads(
            prompts[-1].removeprefix("topology2-tool-result:")
        )
        self.assertEqual(
            continuation["provider_response_id"], "native-response-1"
        )
        self.assertEqual(continuation["tool_call_id"], "native-call-1")
        self.assertEqual(result["output"], "native continuation complete")

    def test_state_survives_actor_process_restart(self):
        written = self.tool("put-1", arguments={"key": "name", "value": "Ada"})
        self.assertEqual(written["version"], 1)
        self.restart_actor()
        read = self.tool("get-1", "state_get", {"key": "name"})
        self.assertTrue(read["found"])
        self.assertEqual(read["value"], "Ada")

    def test_duplicate_delivery_replays_one_effect(self):
        first = self.tool("put-1")
        second = self.tool("put-1")
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["version"], second["version"])
        self.assertEqual(
            self.actor.operation_counts(),
            {"operations": 1, "effects": 1, "attempts": 2},
        )

    def test_same_key_with_different_arguments_is_conflict(self):
        self.tool("put-1", arguments={"key": "value", "value": 1})
        with self.assertRaises(HTTPStatusError) as caught:
            self.tool("put-1", arguments={"key": "value", "value": 2})
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.actor.get_state("value")["value"], 1)

    def test_before_commit_failure_rolls_back_for_safe_retry(self):
        with self.assertRaises(HTTPStatusError) as caught:
            self.tool("put-1", fault="before_commit")
        self.assertEqual(caught.exception.status, 503)
        self.assertIsNone(self.actor.get_state("counter"))
        completed = self.tool("put-1")
        self.assertEqual(completed["version"], 1)
        self.assertEqual(self.actor.operation_counts()["effects"], 1)

    def test_lost_reply_after_commit_retries_without_second_effect(self):
        completed = self.tool(
            "put-1",
            fault="after_commit_drop_reply",
            retry_connection_loss=True,
        )
        self.assertTrue(completed["duplicate"])
        self.assertEqual(completed["version"], 1)
        self.assertEqual(
            self.actor.operation_counts(),
            {"operations": 1, "effects": 1, "attempts": 2},
        )

    def test_retryable_gateway_error_is_retried_with_same_identity(self):
        replay = {
            "tool_name": "state_put",
            "key": "counter",
            "value": 1,
            "version": 1,
            "duplicate": True,
        }
        with patch(
            "poc.external_loop.request_json",
            side_effect=[HTTPStatusError(503, {"error": "proxy reset"}), (200, replay)],
        ) as mocked:
            completed = self.tool("put-gateway", retry_connection_loss=True)
        self.assertTrue(completed["duplicate"])
        self.assertEqual(mocked.call_count, 2)
        first_payload = mocked.call_args_list[0].args[2]
        retry_payload = mocked.call_args_list[1].args[2]
        self.assertEqual(first_payload["tool_call_id"], retry_payload["tool_call_id"])
        self.assertEqual(retry_payload["attempt"], 2)

    def test_wrong_tenant_is_rejected_before_actor_call(self):
        with self.assertRaises(UnknownSession):
            self.loop.execute_tool(
                "tenant-b",
                "session-1",
                "turn-1",
                "put-1",
                "state_put",
                {"key": "value", "value": 1},
            )
        self.assertEqual(self.actor.operation_counts()["attempts"], 0)

    def test_actor_rejects_forged_tenant_and_uid(self):
        payload = {
            "tenant_id": "tenant-b",
            "agent_session_id": "session-1",
            "actor_name": "actor-1",
            "actor_uid": "uid-1",
            "actor_generation": 1,
            "turn_id": "turn-1",
            "tool_call_id": "put-1",
            "tool_name": "state_put",
            "arguments": {"key": "value", "value": 1},
        }
        with self.assertRaises(HTTPStatusError) as caught:
            request_json("POST", f"{self.actor_url}/v1/tools/execute", payload)
        self.assertEqual(caught.exception.status, 403)
        payload["tenant_id"] = "tenant-a"
        payload["actor_uid"] = "forged"
        with self.assertRaises(HTTPStatusError) as caught:
            request_json("POST", f"{self.actor_url}/v1/tools/execute", payload)
        self.assertEqual(caught.exception.status, 409)

    def test_stale_generation_is_rejected_before_dispatch(self):
        with self.assertRaises(StaleMapping):
            self.tool("put-1", expected_generation=0)
        self.assertEqual(self.actor.operation_counts()["attempts"], 0)

    def test_deleted_session_rejects_late_delivery(self):
        self.loop.delete_session("tenant-a", "session-1")
        with self.assertRaises(SessionClosed):
            self.tool("put-1")
        self.assertEqual(self.actor.operation_counts()["attempts"], 0)

    def test_unknown_tool_is_rejected_before_dispatch(self):
        with self.assertRaises(ValueError):
            self.tool("call-1", "shell", {"command": "echo unsafe"})
        self.assertEqual(self.actor.operation_counts()["attempts"], 0)

    def test_same_session_tool_calls_are_serialized(self):
        def write(number):
            return self.tool(
                f"put-{number}",
                arguments={"key": f"key-{number}", "value": number},
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(write, (1, 2)))
        self.assertEqual({item["value"] for item in results}, {1, 2})
        self.assertEqual(self.actor.operation_counts()["effects"], 2)

    def test_non_json_http_error_is_preserved(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), PlainErrorHandler)
        with (
            RunningServer(server) as url,
            self.assertRaises(HTTPStatusError) as caught,
        ):
            request_json("GET", url)
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.body["error"], "actor is resuming")


if __name__ == "__main__":
    unittest.main()
