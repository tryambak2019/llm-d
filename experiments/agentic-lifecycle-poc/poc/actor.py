"""Stateful actor endpoint that submits work and handles completion wakeups."""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .events import emit
from .httpjson import HTTPStatusError, request_json


class ActorService:
    def __init__(self, database: str, broker_url: str, atespace: str, actor_name: str):
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(database, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._broker_url = broker_url.rstrip("/")
        self._atespace = atespace
        self._actor_name = actor_name
        with self._connection:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS turns (
                    turn_id TEXT PRIMARY KEY,
                    request_id TEXT UNIQUE NOT NULL,
                    generation INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    completion_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )

    def close(self) -> None:
        self._connection.close()

    def submit_turn(self, body: dict[str, Any]) -> dict[str, Any]:
        turn_id = str(body.get("turn_id", ""))
        actor_name = str(body.get("actor_name", self._actor_name))
        delay_ms = int(body.get("delay_ms", 0))
        if not turn_id or not actor_name or delay_ms < 0:
            raise ValueError(
                "turn_id, actor_name, and non-negative delay_ms are required"
            )
        with self._lock:
            existing = self._connection.execute(
                "SELECT * FROM turns WHERE turn_id=?", (turn_id,)
            ).fetchone()
        if existing is not None:
            return self._public(existing, duplicate=True)
        _, accepted = request_json(
            "POST",
            f"{self._broker_url}/v1/requests",
            {
                "actor": {"atespace": self._atespace, "name": actor_name},
                "turn_id": turn_id,
                "delay_ms": delay_ms,
                "payload": body.get("payload"),
            },
        )
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT INTO turns(turn_id, request_id, generation, status) VALUES (?, ?, ?, 'pending')",
                (turn_id, accepted["request_id"], accepted["generation"]),
            )
            row = self._connection.execute(
                "SELECT * FROM turns WHERE turn_id=?", (turn_id,)
            ).fetchone()
        emit(
            "request_submitted",
            "actor",
            accepted["request_id"],
            generation=accepted["generation"],
            turn_id=turn_id,
            actor_atespace=self._atespace,
            actor_name=actor_name,
        )
        return self._public(row)

    def handle_completion(self, body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        request_id = str(body.get("request_id", ""))
        generation = int(body.get("generation", 0))
        if not request_id or generation < 1:
            raise ValueError("request_id and positive generation are required")
        emit("notification_delivered", "actor", request_id, generation=generation)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM turns WHERE request_id=?", (request_id,)
            ).fetchone()
        if row is None:
            raise LookupError("unknown request")
        if row["generation"] != generation:
            raise RuntimeError("generation mismatch")
        if row["status"] in {"completed", "failed"}:
            return self._public(row, duplicate=True), True
        _, broker_result = request_json(
            "GET", f"{self._broker_url}/v1/requests/{request_id}"
        )
        if broker_result["status"] not in {"completed", "failed"}:
            raise BlockingIOError("result is not committed")
        if broker_result["generation"] != generation:
            raise RuntimeError("broker generation mismatch")
        with self._lock, self._connection:
            updated = self._connection.execute(
                """
                UPDATE turns
                SET status=?, result_json=?, completion_count=completion_count+1
                WHERE request_id=? AND status='pending'
                """,
                (
                    broker_result["status"],
                    json.dumps(broker_result["result"], sort_keys=True),
                    request_id,
                ),
            )
            row = self._connection.execute(
                "SELECT * FROM turns WHERE request_id=?", (request_id,)
            ).fetchone()
        if updated.rowcount == 0:
            return self._public(row, duplicate=True), True
        emit("result_retrieved", "actor", request_id, generation=generation)
        event = "turn_completed" if row["status"] == "completed" else "turn_failed"
        emit(event, "actor", request_id, generation=generation, turn_id=row["turn_id"])
        return self._public(row), False

    def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM turns WHERE turn_id=?", (turn_id,)
            ).fetchone()
        return None if row is None else self._public(row)

    @staticmethod
    def _public(row: sqlite3.Row, duplicate: bool = False) -> dict[str, Any]:
        result = {
            "turn_id": row["turn_id"],
            "request_id": row["request_id"],
            "generation": row["generation"],
            "status": row["status"],
            "completion_count": row["completion_count"],
            "duplicate": duplicate,
        }
        if row["result_json"] is not None:
            result["result"] = json.loads(row["result_json"])
        return result


class ActorHandler(BaseHTTPRequestHandler):
    service: ActorService

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/readyz":
            self._send(HTTPStatus.OK, {"status": "ready"})
            return
        prefix = "/v1/turns/"
        if path.startswith(prefix):
            turn = self.service.get_turn(path[len(prefix) :])
            if turn is not None:
                self._send(HTTPStatus.OK, turn)
                return
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self._read_json()
            if path == "/v1/turns":
                self._send(HTTPStatus.ACCEPTED, self.service.submit_turn(body))
                return
            if path == "/v1/completions":
                result, duplicate = self.service.handle_completion(body)
                self._send(HTTPStatus.OK, result | {"duplicate": duplicate})
                return
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        except ValueError as error:
            self._send(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except LookupError as error:
            self._send(HTTPStatus.NOT_FOUND, {"error": str(error)})
        except BlockingIOError as error:
            self._send(HTTPStatus.CONFLICT, {"error": str(error)})
        except (RuntimeError, HTTPStatusError) as error:
            self._send(HTTPStatus.BAD_GATEWAY, {"error": str(error)})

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


def make_server(host: str, port: int, service: ActorService) -> ThreadingHTTPServer:
    handler = type("ConfiguredActorHandler", (ActorHandler,), {"service": service})
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--database", default="/data/actor.sqlite")
    parser.add_argument("--broker-url", required=True)
    parser.add_argument("--atespace", required=True)
    parser.add_argument("--actor-name", required=True)
    args = parser.parse_args()
    service = ActorService(
        args.database, args.broker_url, args.atespace, args.actor_name
    )
    server = make_server(args.host, args.port, service)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        service.close()


if __name__ == "__main__":
    main()
