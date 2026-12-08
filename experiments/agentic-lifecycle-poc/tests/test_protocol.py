from __future__ import annotations

import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from poc.actor import ActorService
from poc.actor import make_server as make_actor_server
from poc.broker import BrokerStore
from poc.broker import make_server as make_broker_server
from poc.fake_inference import FakeInferenceService
from poc.fake_inference import make_server as make_fake_inference_server
from poc.experiment import build_completion_evidence
from poc.httpjson import HTTPStatusError, request_json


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


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.broker_database = str(root / "broker.sqlite")
        self.actor_database = str(root / "actor.sqlite")
        self.broker_store = BrokerStore(self.broker_database)
        self.broker_server = make_broker_server("127.0.0.1", 0, self.broker_store)
        self.broker_context = RunningServer(self.broker_server)
        self.broker_url = self.broker_context.__enter__()
        self.actor_service = ActorService(
            self.actor_database, self.broker_url, "test-space", "agent-1"
        )
        self.actor_server = make_actor_server("127.0.0.1", 0, self.actor_service)
        self.actor_context = RunningServer(self.actor_server)
        self.actor_url = self.actor_context.__enter__()

    def tearDown(self):
        self.actor_context.__exit__(None, None, None)
        self.actor_service.close()
        self.broker_context.__exit__(None, None, None)
        self.broker_store.close()
        self.tempdir.cleanup()

    def submit(self, delay_ms=0):
        _, result = request_json(
            "POST",
            f"{self.actor_url}/v1/turns",
            {"turn_id": "turn-1", "delay_ms": delay_ms, "payload": {"prompt": "hello"}},
        )
        return result

    def restart_broker(self):
        port = urlparse(self.broker_url).port
        self.broker_context.__exit__(None, None, None)
        self.broker_store.close()
        self.broker_store = BrokerStore(self.broker_database)
        self.broker_server = make_broker_server(
            "127.0.0.1", port, self.broker_store
        )
        self.broker_context = RunningServer(self.broker_server)
        self.broker_url = self.broker_context.__enter__()

    def restart_actor(self):
        port = urlparse(self.actor_url).port
        self.actor_context.__exit__(None, None, None)
        self.actor_service.close()
        self.actor_service = ActorService(
            self.actor_database, self.broker_url, "test-space", "agent-1"
        )
        self.actor_server = make_actor_server(
            "127.0.0.1", port, self.actor_service
        )
        self.actor_context = RunningServer(self.actor_server)
        self.actor_url = self.actor_context.__enter__()

    def test_completion_is_exactly_once_under_duplicate_notification(self):
        submitted = self.submit()
        notification = {
            "request_id": submitted["request_id"],
            "generation": submitted["generation"],
        }
        _, first = request_json(
            "POST", f"{self.actor_url}/v1/completions", notification
        )
        _, second = request_json(
            "POST", f"{self.actor_url}/v1/completions", notification
        )
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["completion_count"], 1)
        self.assertFalse(first["duplicate"])
        self.assertEqual(second["completion_count"], 1)
        self.assertTrue(second["duplicate"])

    def test_notification_before_result_commit_is_rejected(self):
        submitted = self.submit(delay_ms=60_000)
        with self.assertRaises(HTTPStatusError) as caught:
            request_json(
                "POST",
                f"{self.actor_url}/v1/completions",
                {
                    "request_id": submitted["request_id"],
                    "generation": submitted["generation"],
                },
            )
        self.assertEqual(caught.exception.status, 409)

    def test_concurrent_notifications_complete_once(self):
        submitted = self.submit()
        notification = {
            "request_id": submitted["request_id"],
            "generation": submitted["generation"],
        }
        barrier = threading.Barrier(2)

        def notify():
            barrier.wait()
            return request_json(
                "POST", f"{self.actor_url}/v1/completions", notification
            )[1]

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: notify(), range(2)))

        self.assertEqual(sum(not result["duplicate"] for result in results), 1)
        self.assertEqual({result["completion_count"] for result in results}, {1})

    def test_submit_is_idempotent_per_actor_turn(self):
        first = self.submit()
        second = self.submit()
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertTrue(second["duplicate"])

    def test_committed_result_and_turn_survive_restarts_before_notification(self):
        submitted = self.submit()
        _, terminal = request_json(
            "GET", f"{self.broker_url}/v1/requests/{submitted['request_id']}"
        )
        self.assertEqual(terminal["status"], "completed")

        self.restart_broker()
        self.restart_actor()

        notification = {
            "request_id": submitted["request_id"],
            "generation": submitted["generation"],
        }
        _, completed = request_json(
            "POST", f"{self.actor_url}/v1/completions", notification
        )
        _, duplicate = request_json(
            "POST", f"{self.actor_url}/v1/completions", notification
        )
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["completion_count"], 1)
        self.assertFalse(completed["duplicate"])
        self.assertEqual(duplicate["completion_count"], 1)
        self.assertTrue(duplicate["duplicate"])

    def test_completion_evidence_contains_terminal_turns_and_duplicate_counts(self):
        submitted = [
            {
                "actor": "agent-1",
                "turn_id": "turn-1",
                "request_id": "request-1",
                "generation": 1,
                "status": "pending",
                "completion_count": 0,
            }
        ]
        responses = [
            [
                {
                    "status": "completed",
                    "completion_count": 1,
                    "duplicate": False,
                    "result": {"output": "done"},
                },
                {
                    "status": "completed",
                    "completion_count": 1,
                    "duplicate": True,
                    "result": {"output": "done"},
                },
            ]
        ]
        turns, evidence = build_completion_evidence(submitted, responses)
        self.assertEqual(turns[0]["status"], "completed")
        self.assertEqual(turns[0]["completion_count"], 1)
        self.assertTrue(turns[0]["result_present"])
        self.assertEqual(turns[0]["notification_attempts"], 2)
        self.assertEqual(turns[0]["duplicate_notifications"], 1)
        self.assertEqual(evidence["successful_turns"], 1)
        self.assertEqual(evidence["retrieved_results"], 1)
        self.assertEqual(evidence["notification_attempts"], 2)
        self.assertEqual(evidence["duplicate_notifications"], 1)
        self.assertEqual(evidence["duplicate_application_completions"], 0)


class HTTPInferenceProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.fake_service = FakeInferenceService(delay_ms=25)
        self.fake_context = RunningServer(
            make_fake_inference_server("127.0.0.1", 0, self.fake_service)
        )
        self.fake_url = self.fake_context.__enter__()
        self.broker_store = BrokerStore(
            str(root / "broker.sqlite"),
            inference_url=f"{self.fake_url}/v1/completions",
            inference_model="Qwen/Qwen3-1.7B",
            inference_timeout=2,
            inference_headers={"Authorization": "Bearer test-token"},
        )
        self.broker_context = RunningServer(
            make_broker_server("127.0.0.1", 0, self.broker_store)
        )
        self.broker_url = self.broker_context.__enter__()
        self.actors = []
        for number in range(1, 6):
            service = ActorService(
                str(root / f"actor-{number}.sqlite"),
                self.broker_url,
                "test-space",
                f"agent-{number}",
            )
            context = RunningServer(make_actor_server("127.0.0.1", 0, service))
            url = context.__enter__()
            self.actors.append((service, context, url))

    def tearDown(self):
        for service, context, _ in reversed(self.actors):
            context.__exit__(None, None, None)
            service.close()
        self.broker_context.__exit__(None, None, None)
        self.broker_store.close()
        self.fake_context.__exit__(None, None, None)
        self.tempdir.cleanup()

    def wait_terminal(self, request_id: str) -> dict:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            _, result = request_json(
                "GET", f"{self.broker_url}/v1/requests/{request_id}"
            )
            if result["status"] in {"completed", "failed"}:
                return result
            time.sleep(0.01)
        self.fail(f"request did not become terminal: {request_id}")

    def test_five_actors_complete_through_http_inference(self):
        def submit(index_and_actor):
            index, (_, _, actor_url) = index_and_actor
            return request_json(
                "POST",
                f"{actor_url}/v1/turns",
                {
                    "turn_id": f"turn-{index}",
                    "payload": {"prompt": f"hello-{index}", "max_tokens": 8},
                },
            )[1]

        with ThreadPoolExecutor(max_workers=5) as executor:
            submitted = list(executor.map(submit, enumerate(self.actors, start=1)))
            terminal = list(
                executor.map(
                    self.wait_terminal,
                    [item["request_id"] for item in submitted],
                )
            )

            def notify(actor_and_turn):
                (_, _, actor_url), turn = actor_and_turn
                return request_json(
                    "POST",
                    f"{actor_url}/v1/completions",
                    {
                        "request_id": turn["request_id"],
                        "generation": turn["generation"],
                    },
                )[1]

            completed = list(executor.map(notify, zip(self.actors, submitted)))

        self.assertEqual({item["status"] for item in terminal}, {"completed"})
        self.assertEqual({item["status"] for item in completed}, {"completed"})
        self.assertEqual({item["completion_count"] for item in completed}, {1})
        self.assertEqual(len(self.fake_service.requests), 5)
        self.assertEqual(
            {item["request_id"] for item in self.fake_service.requests},
            {item["request_id"] for item in submitted},
        )
        self.assertEqual(
            {item["body"]["model"] for item in self.fake_service.requests},
            {"Qwen/Qwen3-1.7B"},
        )
        self.assertEqual(
            {item["headers"]["Authorization"] for item in self.fake_service.requests},
            {"Bearer test-token"},
        )

    def test_http_inference_failure_becomes_terminal_actor_result(self):
        self.fake_service.fail_prompt = "fail"
        _, submitted = request_json(
            "POST",
            f"{self.actors[0][2]}/v1/turns",
            {"turn_id": "turn-fail", "payload": {"prompt": "fail"}},
        )
        terminal = self.wait_terminal(submitted["request_id"])
        self.assertEqual(terminal["status"], "failed")
        self.assertTrue(terminal["result"]["retryable"])

        _, actor_result = request_json(
            "POST",
            f"{self.actors[0][2]}/v1/completions",
            {
                "request_id": submitted["request_id"],
                "generation": submitted["generation"],
            },
        )
        self.assertEqual(actor_result["status"], "failed")
        self.assertEqual(actor_result["completion_count"], 1)

    def test_http_inference_preserves_post_across_same_origin_303(self):
        self.fake_service.redirect_once = True
        _, submitted = request_json(
            "POST",
            f"{self.actors[0][2]}/v1/turns",
            {"turn_id": "turn-redirect", "payload": {"prompt": "redirect"}},
        )
        terminal = self.wait_terminal(submitted["request_id"])
        self.assertEqual(terminal["status"], "completed")
        self.assertEqual(len(self.fake_service.requests), 1)
        self.assertEqual(self.fake_service.requests[0]["body"]["prompt"], "redirect")


if __name__ == "__main__":
    unittest.main()
