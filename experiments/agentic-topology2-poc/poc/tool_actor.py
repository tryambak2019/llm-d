"""Session-pinned stateful tool executor for the Topology 2 PoC."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import unquote, urlparse

from .events import emit


class RoutingError(RuntimeError):
    """The request does not belong to this actor incarnation."""


class IdempotencyConflict(RuntimeError):
    """An idempotency key was reused with a different operation."""


class InjectedBeforeCommit(RuntimeError):
    """Deterministic rollback injection used by protocol tests."""


class DropReplyAfterCommit(RuntimeError):
    """The operation committed, but the HTTP reply must be dropped."""


def _canonical_hash(tool_name: str, arguments: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"tool_name": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class ToolActorService:
    """Durable, serialized tool service bound to one external session."""

    ALLOWED_TOOLS: ClassVar[frozenset[str]] = frozenset({"state_get", "state_put"})

    def __init__(
        self,
        database: str,
        tenant_id: str,
        session_id: str,
        actor_name: str,
        actor_uid: str,
        actor_generation: int,
        session_epoch: int = 1,
    ) -> None:
        if (
            not all((tenant_id, session_id, actor_name, actor_uid))
            or actor_generation < 1
            or session_epoch < 1
        ):
            raise ValueError(
                "tenant, session, actor, and positive generation are required"
            )
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(database, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._lock = threading.Lock()
        self.tenant_id = tenant_id
        self.session_id = session_id
        self.actor_name = actor_name
        self.actor_uid = actor_uid
        self.actor_generation = actor_generation
        self.session_epoch = session_epoch
        with self._connection:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS operations (
                    idempotency_key TEXT PRIMARY KEY,
                    argument_hash TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL,
                    effect_applied INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT
                )
                """
            )
            rows = self._connection.execute(
                "SELECT idempotency_key FROM operations"
            ).fetchall()
            for row in rows:
                legacy = json.loads(row["idempotency_key"])
                if isinstance(legacy, list) and len(legacy) == 5:
                    migrated = legacy[:2] + [self.session_epoch] + legacy[2:]
                    self._connection.execute(
                        "UPDATE operations SET idempotency_key=? WHERE idempotency_key=?",
                        (
                            json.dumps(migrated, separators=(",", ":")),
                            row["idempotency_key"],
                        ),
                    )
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS state (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    version INTEGER NOT NULL
                )
                """
            )

    def close(self) -> None:
        self._connection.close()

    def execute(self, body: dict[str, Any]) -> dict[str, Any]:
        identity = self._validate_identity(body)
        tool_name = str(body.get("tool_name", ""))
        arguments = body.get("arguments")
        if tool_name not in self.ALLOWED_TOOLS:
            raise ValueError(f"unsupported or unclassified tool: {tool_name!r}")
        if not isinstance(arguments, dict):
            raise TypeError("arguments must be an object")
        argument_hash = _canonical_hash(tool_name, arguments)
        idempotency_key = json.dumps(identity, separators=(",", ":"))
        fault = str(body.get("fault", ""))
        if fault not in {"", "before_commit", "after_commit_drop_reply"}:
            raise ValueError(f"unknown fault injection: {fault}")

        emit(
            "tool_execution_started",
            "tool-actor",
            **self._event_identity(body),
            tool_name=tool_name,
        )
        with self._lock:
            existing = self._connection.execute(
                "SELECT * FROM operations WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["argument_hash"] != argument_hash:
                    raise IdempotencyConflict(
                        "idempotency key was reused with different arguments"
                    )
                if existing["status"] != "committed":
                    raise RuntimeError("operation has a non-terminal durable state")
                with self._connection:
                    self._connection.execute(
                        "UPDATE operations SET attempt_count=attempt_count+1 "
                        "WHERE idempotency_key=?",
                        (idempotency_key,),
                    )
                result = json.loads(existing["result_json"])
                emit(
                    "tool_result_replayed",
                    "tool-actor",
                    **self._event_identity(body),
                    tool_name=tool_name,
                )
                return result | {
                    "session_epoch": self.session_epoch,
                    "duplicate": True,
                }

            try:
                self._connection.execute("BEGIN IMMEDIATE")
                self._connection.execute(
                    """
                    INSERT INTO operations(
                        idempotency_key, argument_hash, tool_name, status,
                        attempt_count, effect_applied
                    ) VALUES (?, ?, ?, 'running', 1, 0)
                    """,
                    (idempotency_key, argument_hash, tool_name),
                )
                result, effect_applied = self._apply(tool_name, arguments)
                if fault == "before_commit":
                    raise InjectedBeforeCommit("injected failure before commit")
                public = {
                    **result,
                    "tenant_id": self.tenant_id,
                    "agent_session_id": self.session_id,
                    "actor_name": self.actor_name,
                    "actor_uid": self.actor_uid,
                    "actor_generation": self.actor_generation,
                    "session_epoch": self.session_epoch,
                    "turn_id": identity[3],
                    "tool_call_id": identity[4],
                    "duplicate": False,
                }
                self._connection.execute(
                    """
                    UPDATE operations
                    SET status='committed', effect_applied=?, result_json=?
                    WHERE idempotency_key=?
                    """,
                    (
                        effect_applied,
                        json.dumps(public, sort_keys=True),
                        idempotency_key,
                    ),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise

        emit(
            "tool_effect_committed",
            "tool-actor",
            **self._event_identity(body),
            tool_name=tool_name,
            effect_applied=bool(effect_applied),
        )
        if fault == "after_commit_drop_reply":
            raise DropReplyAfterCommit("injected reply loss after commit")
        return public

    def get_state(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT value_json, version FROM state WHERE key=?", (key,)
            ).fetchone()
        if row is None:
            return None
        return {
            "key": key,
            "value": json.loads(row["value_json"]),
            "version": row["version"],
        }

    def operation_counts(self) -> dict[str, int]:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT COUNT(*) AS operations,
                       COALESCE(SUM(effect_applied), 0) AS effects,
                       COALESCE(SUM(attempt_count), 0) AS attempts
                FROM operations WHERE status='committed'
                """
            ).fetchone()
        return dict(row)

    def _validate_identity(
        self, body: dict[str, Any]
    ) -> tuple[str, str, int, str, str, int]:
        tenant = str(body.get("tenant_id", ""))
        session = str(body.get("agent_session_id", ""))
        actor = str(body.get("actor_name", ""))
        actor_uid = str(body.get("actor_uid", ""))
        generation = int(body.get("actor_generation", 0))
        session_epoch = int(body.get("session_epoch", 0))
        turn_id = str(body.get("turn_id", ""))
        tool_call_id = str(body.get("tool_call_id", ""))
        if not turn_id or not tool_call_id:
            raise ValueError("turn_id and tool_call_id are required")
        if tenant != self.tenant_id:
            raise PermissionError("authenticated tenant does not own this actor")
        if (
            session != self.session_id
            or actor != self.actor_name
            or actor_uid != self.actor_uid
        ):
            raise RoutingError("session-to-actor mapping mismatch")
        if generation != self.actor_generation:
            raise RoutingError("stale actor generation")
        if session_epoch != self.session_epoch:
            raise RoutingError("stale session epoch")
        return tenant, session, session_epoch, turn_id, tool_call_id, generation

    def _event_identity(self, body: dict[str, Any]) -> dict[str, Any]:
        return {
            "tenant_id": body.get("tenant_id"),
            "agent_session_id": body.get("agent_session_id"),
            "actor_name": body.get("actor_name"),
            "actor_uid": body.get("actor_uid"),
            "actor_generation": body.get("actor_generation"),
            "session_epoch": body.get("session_epoch"),
            "turn_id": body.get("turn_id"),
            "tool_call_id": body.get("tool_call_id"),
            "attempt": body.get("attempt", 1),
        }

    def _apply(
        self, tool_name: str, arguments: dict[str, Any]
    ) -> tuple[dict[str, Any], int]:
        key = str(arguments.get("key", ""))
        if not key:
            raise ValueError("tool arguments require a non-empty key")
        row = self._connection.execute(
            "SELECT value_json, version FROM state WHERE key=?", (key,)
        ).fetchone()
        if tool_name == "state_get":
            if row is None:
                return {"tool_name": tool_name, "key": key, "found": False}, 0
            return {
                "tool_name": tool_name,
                "key": key,
                "found": True,
                "value": json.loads(row["value_json"]),
                "version": row["version"],
            }, 0

        if "value" not in arguments:
            raise ValueError("state_put requires a value")
        version = 1 if row is None else int(row["version"]) + 1
        value_json = json.dumps(arguments["value"], sort_keys=True)
        self._connection.execute(
            """
            INSERT INTO state(key, value_json, version) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json=excluded.value_json, version=excluded.version
            """,
            (key, value_json, version),
        )
        return {
            "tool_name": tool_name,
            "key": key,
            "value": arguments["value"],
            "version": version,
        }, 1


class ToolActorHandler(BaseHTTPRequestHandler):
    service: ToolActorService

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/readyz":
            self._send(HTTPStatus.OK, {"status": "ready"})
            return
        if path == "/v1/debug/counts":
            self._send(HTTPStatus.OK, self.service.operation_counts())
            return
        prefix = "/v1/state/"
        if path.startswith(prefix):
            result = self.service.get_state(unquote(path[len(prefix) :]))
            if result is None:
                self._send(HTTPStatus.NOT_FOUND, {"error": "state key not found"})
            else:
                self._send(HTTPStatus.OK, result)
            return
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/v1/tools/execute":
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        try:
            result = self.service.execute(self._read_json())
        except DropReplyAfterCommit:
            self.close_connection = True
            return
        except PermissionError as error:
            self._send(HTTPStatus.FORBIDDEN, {"error": str(error), "retryable": False})
            return
        except (RoutingError, IdempotencyConflict) as error:
            self._send(HTTPStatus.CONFLICT, {"error": str(error), "retryable": False})
            return
        except InjectedBeforeCommit as error:
            self._send(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": str(error), "retryable": True},
            )
            return
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            self._send(
                HTTPStatus.BAD_REQUEST, {"error": str(error), "retryable": False}
            )
            return
        self._send(HTTPStatus.OK, result)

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


def make_server(host: str, port: int, service: ToolActorService) -> ThreadingHTTPServer:
    handler = type(
        "ConfiguredToolActorHandler", (ToolActorHandler,), {"service": service}
    )
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--database", default="/data/topology2.sqlite")
    parser.add_argument("--identity-dir", type=Path)
    parser.add_argument("--tenant-id")
    parser.add_argument("--session-id")
    parser.add_argument("--actor-name")
    parser.add_argument("--actor-uid")
    parser.add_argument("--actor-generation", type=int, default=1)
    args = parser.parse_args()
    tenant_id = args.tenant_id
    actor_name = args.actor_name
    actor_uid = args.actor_uid
    if args.identity_dir is not None:
        tenant_id = (args.identity_dir / "atespace").read_text()
        actor_name = (args.identity_dir / "actor-name").read_text()
        actor_uid = (args.identity_dir / "actor-uid").read_text()
    session_id = args.session_id or actor_name
    service = ToolActorService(
        args.database,
        tenant_id or "",
        session_id or "",
        actor_name or "",
        actor_uid or "",
        args.actor_generation,
    )
    server = make_server(args.host, args.port, service)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        service.close()


if __name__ == "__main__":
    main()
