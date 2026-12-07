from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from poc.actor import ActorService, make_server as make_actor_server
from poc.broker import BrokerStore, make_server as make_broker_server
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
        self.broker_store = BrokerStore(str(root / "broker.sqlite"))
        self.broker_server = make_broker_server("127.0.0.1", 0, self.broker_store)
        self.broker_context = RunningServer(self.broker_server)
        self.broker_url = self.broker_context.__enter__()
        self.actor_service = ActorService(
            str(root / "actor.sqlite"), self.broker_url, "test-space", "agent-1"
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

    def test_completion_is_exactly_once_under_duplicate_notification(self):
        submitted = self.submit()
        notification = {
            "request_id": submitted["request_id"],
            "generation": submitted["generation"],
        }
        _, first = request_json("POST", f"{self.actor_url}/v1/completions", notification)
        _, second = request_json("POST", f"{self.actor_url}/v1/completions", notification)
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
                {"request_id": submitted["request_id"], "generation": submitted["generation"]},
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
            return request_json("POST", f"{self.actor_url}/v1/completions", notification)[1]

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: notify(), range(2)))

        self.assertEqual(sum(not result["duplicate"] for result in results), 1)
        self.assertEqual({result["completion_count"] for result in results}, {1})

    def test_submit_is_idempotent_per_actor_turn(self):
        first = self.submit()
        second = self.submit()
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertTrue(second["duplicate"])


if __name__ == "__main__":
    unittest.main()
