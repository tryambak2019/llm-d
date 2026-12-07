"""Durable deterministic stand-in for asynchronous LLM inference."""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .events import emit


class BrokerStore:
    def __init__(self, database: str):
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(database, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._connection:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    actor_atespace TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    ready_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    result_json TEXT
                )
                """
            )
            self._connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS requests_turn ON requests(actor_atespace, actor_name, turn_id)"
            )

    def close(self) -> None:
        self._connection.close()

    def submit(self, body: dict[str, Any]) -> dict[str, Any]:
        actor = body.get("actor") or {}
        atespace = str(actor.get("atespace", ""))
        actor_name = str(actor.get("name", ""))
        turn_id = str(body.get("turn_id", ""))
        delay_ms = int(body.get("delay_ms", 0))
        if not atespace or not actor_name or not turn_id or delay_ms < 0:
            raise ValueError("actor.atespace, actor.name, turn_id, and non-negative delay_ms are required")
        request_id = str(uuid.uuid4())
        payload_json = json.dumps(body.get("payload"), sort_keys=True)
        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT * FROM requests WHERE actor_atespace=? AND actor_name=? AND turn_id=?",
                (atespace, actor_name, turn_id),
            ).fetchone()
            if existing is not None:
                return self._public(existing)
            self._connection.execute(
                "INSERT INTO requests VALUES (?, 1, ?, ?, ?, ?, 'pending', ?, NULL)",
                (request_id, atespace, actor_name, turn_id, time.time() + delay_ms / 1000, payload_json),
            )
            row = self._connection.execute(
                "SELECT * FROM requests WHERE request_id=?", (request_id,)
            ).fetchone()
        emit("inference_accepted", "mock-broker", request_id, generation=1, delay_ms=delay_ms)
        return self._public(row)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT * FROM requests WHERE request_id=?", (request_id,)
            ).fetchone()
            if row is None:
                return None
            if row["status"] == "pending" and row["ready_at"] <= time.time():
                result = {
                    "finish_reason": "mock_complete",
                    "output": f"deterministic-result:{request_id}",
                    "payload": json.loads(row["payload_json"]),
                }
                self._connection.execute(
                    "UPDATE requests SET status='completed', result_json=? WHERE request_id=?",
                    (json.dumps(result, sort_keys=True), request_id),
                )
                row = self._connection.execute(
                    "SELECT * FROM requests WHERE request_id=?", (request_id,)
                ).fetchone()
                emit("result_committed", "mock-broker", request_id, generation=row["generation"])
            return self._public(row)

    @staticmethod
    def _public(row: sqlite3.Row) -> dict[str, Any]:
        response = {
            "request_id": row["request_id"],
            "generation": row["generation"],
            "status": row["status"],
        }
        if row["result_json"] is not None:
            response["result"] = json.loads(row["result_json"])
        return response


class BrokerHandler(BaseHTTPRequestHandler):
    store: BrokerStore

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/readyz":
            self._send(HTTPStatus.OK, {"status": "ready"})
            return
        prefix = "/v1/requests/"
        if not path.startswith(prefix):
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        result = self.store.get(path[len(prefix) :])
        if result is None:
            self._send(HTTPStatus.NOT_FOUND, {"error": "request not found"})
            return
        self._send(HTTPStatus.OK, result)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/v1/requests":
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        try:
            result = self.store.submit(self._read_json())
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            self._send(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        self._send(HTTPStatus.ACCEPTED, result)

    def log_message(self, format: str, *args: object) -> None:
        return

    def _read_json(self) -> dict[str, Any]:
        size = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(size) or b"{}")

    def _send(self, status: HTTPStatus, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def make_server(host: str, port: int, store: BrokerStore) -> ThreadingHTTPServer:
    handler = type("ConfiguredBrokerHandler", (BrokerHandler,), {"store": store})
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--database", default="/data/broker.sqlite")
    args = parser.parse_args()
    store = BrokerStore(args.database)
    server = make_server(args.host, args.port, store)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        store.close()


if __name__ == "__main__":
    main()
