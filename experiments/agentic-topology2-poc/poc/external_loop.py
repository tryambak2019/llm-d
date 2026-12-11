"""External history, inference, mapping, and tool dispatch for Topology 2."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

from .events import emit
from .httpjson import request_json


class UnknownSession(LookupError):
    pass


class SessionClosed(RuntimeError):
    pass


class StaleMapping(RuntimeError):
    pass


InferenceFunction = Callable[[str, str, str, str], str]


def deterministic_inference(
    tenant_id: str, session_id: str, request_id: str, prompt: str
) -> str:
    """Deterministic external inference used by the GPU-free gate."""
    return f"deterministic:{tenant_id}:{session_id}:{request_id}:{prompt}"


class ExternalLoop:
    """External runtime that never sends history or model credentials to actors."""

    STATEFUL_TOOLS: ClassVar[frozenset[str]] = frozenset({"state_get", "state_put"})

    def __init__(
        self,
        database: str,
        inference: InferenceFunction = deterministic_inference,
    ) -> None:
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(database, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._database_lock = threading.Lock()
        self._session_locks_lock = threading.Lock()
        self._session_locks: dict[tuple[str, str], threading.Lock] = {}
        self._inference = inference
        with self._connection:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    tenant_id TEXT NOT NULL,
                    agent_session_id TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    actor_uid TEXT NOT NULL,
                    actor_generation INTEGER NOT NULL,
                    actor_url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    PRIMARY KEY(tenant_id, agent_session_id)
                )
                """
            )
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    agent_session_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL
                )
                """
            )

    def close(self) -> None:
        self._connection.close()

    def register_session(
        self,
        tenant_id: str,
        session_id: str,
        actor_name: str,
        actor_uid: str,
        actor_generation: int,
        actor_url: str,
    ) -> None:
        if not all((tenant_id, session_id, actor_name, actor_uid, actor_url)):
            raise ValueError("complete tenant, session, actor, and URL are required")
        if actor_generation < 1:
            raise ValueError("actor generation must be positive")
        with self._database_lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, 'active')
                ON CONFLICT(tenant_id, agent_session_id) DO UPDATE SET
                    actor_name=excluded.actor_name,
                    actor_uid=excluded.actor_uid,
                    actor_generation=excluded.actor_generation,
                    actor_url=excluded.actor_url,
                    status='active'
                """,
                (
                    tenant_id,
                    session_id,
                    actor_name,
                    actor_uid,
                    actor_generation,
                    actor_url.rstrip("/"),
                ),
            )

    def replace_actor(
        self,
        tenant_id: str,
        session_id: str,
        actor_name: str,
        actor_uid: str,
        actor_generation: int,
        actor_url: str,
    ) -> None:
        current = self._resolve(tenant_id, session_id)
        if actor_generation <= current["actor_generation"]:
            raise ValueError("replacement generation must increase")
        self.register_session(
            tenant_id,
            session_id,
            actor_name,
            actor_uid,
            actor_generation,
            actor_url,
        )

    def delete_session(self, tenant_id: str, session_id: str) -> None:
        lock = self._session_lock(tenant_id, session_id)
        with lock, self._database_lock, self._connection:
            updated = self._connection.execute(
                """
                UPDATE sessions SET status='deleted'
                WHERE tenant_id=? AND agent_session_id=? AND status='active'
                """,
                (tenant_id, session_id),
            )
        if updated.rowcount != 1:
            raise UnknownSession(f"no active session: {tenant_id}/{session_id}")

    def run_qa(
        self,
        tenant_id: str,
        session_id: str,
        prompt: str,
        turn_id: str | None = None,
    ) -> dict[str, str]:
        mapping = self._resolve(tenant_id, session_id)
        turn_id = turn_id or str(uuid.uuid4())
        request_id = str(uuid.uuid4())
        emit(
            "turn_started",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
        )
        self._append_history(tenant_id, session_id, turn_id, "user", prompt)
        emit(
            "inference_submitted",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
            inference_request_id=request_id,
        )
        output = self._inference(tenant_id, session_id, request_id, prompt)
        self._append_history(tenant_id, session_id, turn_id, "assistant", output)
        emit(
            "inference_completed",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
            inference_request_id=request_id,
        )
        emit(
            "turn_completed",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
        )
        return {
            "turn_id": turn_id,
            "request_id": request_id,
            "output": output,
            "actor_name": mapping["actor_name"],
        }

    def read_history(self, tenant_id: str, session_id: str) -> list[dict[str, str]]:
        self._resolve(tenant_id, session_id)
        with self._database_lock:
            rows = self._connection.execute(
                """
                SELECT turn_id, role, content FROM history
                WHERE tenant_id=? AND agent_session_id=? ORDER BY sequence
                """,
                (tenant_id, session_id),
            ).fetchall()
        emit(
            "history_read",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            entries=len(rows),
        )
        return [dict(row) for row in rows]

    def execute_tool(
        self,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        tool_call_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        expected_generation: int | None = None,
        fault: str = "",
        retry_connection_loss: bool = False,
    ) -> dict[str, Any]:
        if tool_name not in self.STATEFUL_TOOLS:
            raise ValueError(f"unsupported or unclassified tool: {tool_name!r}")
        lock = self._session_lock(tenant_id, session_id)
        with lock:
            mapping = self._resolve(tenant_id, session_id)
            if (
                expected_generation is not None
                and expected_generation != mapping["actor_generation"]
            ):
                raise StaleMapping("caller used a stale actor generation")
            payload = {
                "tenant_id": tenant_id,
                "agent_session_id": session_id,
                "actor_name": mapping["actor_name"],
                "actor_uid": mapping["actor_uid"],
                "actor_generation": mapping["actor_generation"],
                "turn_id": turn_id,
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "arguments": arguments,
                "attempt": 1,
            }
            if fault:
                payload["fault"] = fault
            emit(
                "tool_dispatch_requested",
                "external-loop",
                **self._event_identity(payload),
                tool_name=tool_name,
            )
            try:
                _, result = request_json(
                    "POST",
                    f"{mapping['actor_url']}/v1/tools/execute",
                    payload,
                    timeout=30,
                )
            except OSError:
                if not retry_connection_loss:
                    raise
                payload["attempt"] = 2
                payload.pop("fault", None)
                _, result = request_json(
                    "POST",
                    f"{mapping['actor_url']}/v1/tools/execute",
                    payload,
                    timeout=30,
                )
            emit(
                "tool_result_returned",
                "external-loop",
                **self._event_identity(payload),
                duplicate=bool(result.get("duplicate")),
            )
            return result

    def _resolve(self, tenant_id: str, session_id: str) -> sqlite3.Row:
        with self._database_lock:
            row = self._connection.execute(
                """
                SELECT * FROM sessions
                WHERE tenant_id=? AND agent_session_id=?
                """,
                (tenant_id, session_id),
            ).fetchone()
        if row is None:
            raise UnknownSession(f"unknown session: {tenant_id}/{session_id}")
        if row["status"] != "active":
            raise SessionClosed(f"session is {row['status']}: {tenant_id}/{session_id}")
        return row

    def _append_history(
        self,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        role: str,
        content: str,
    ) -> None:
        with self._database_lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO history(tenant_id, agent_session_id, turn_id, role, content)
                VALUES (?, ?, ?, ?, ?)
                """,
                (tenant_id, session_id, turn_id, role, content),
            )

    def _session_lock(self, tenant_id: str, session_id: str) -> threading.Lock:
        key = (tenant_id, session_id)
        with self._session_locks_lock:
            return self._session_locks.setdefault(key, threading.Lock())

    @staticmethod
    def _event_identity(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            key: payload[key]
            for key in (
                "tenant_id",
                "agent_session_id",
                "actor_name",
                "actor_uid",
                "actor_generation",
                "turn_id",
                "tool_call_id",
                "attempt",
            )
        }
