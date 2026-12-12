"""External history, inference, mapping, and tool dispatch for Topology 2."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

from .events import emit
from .httpjson import HTTPStatusError, request_json
from .protocol import (
    InferenceResponse,
    encode_tool_result_prompt,
    normalize_response,
    require_final_text,
    require_single_tool_call,
)


class UnknownSession(LookupError):
    pass


class SessionClosed(RuntimeError):
    pass


class StaleMapping(RuntimeError):
    pass


class InjectedExternalLoopCrash(RuntimeError):
    """Deterministic interruption after a durable tool result."""


InferenceFunction = Callable[[str, str, str, str], str | InferenceResponse]
AfterToolResult = Callable[[str, str, str, str, dict[str, Any]], None]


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
        self._session_locks: dict[tuple[str, str], threading.RLock] = {}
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
                    session_epoch INTEGER NOT NULL DEFAULT 1,
                    actor_url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    PRIMARY KEY(tenant_id, agent_session_id)
                )
                """
            )
            columns = {
                row[1]
                for row in self._connection.execute("PRAGMA table_info(sessions)")
            }
            if "session_epoch" not in columns:
                self._connection.execute(
                    "ALTER TABLE sessions ADD COLUMN session_epoch INTEGER NOT NULL DEFAULT 1"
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
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS turns (
                    tenant_id TEXT NOT NULL,
                    agent_session_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    first_request_id TEXT NOT NULL,
                    tool_call_json TEXT,
                    tool_result_json TEXT,
                    provider_response_id TEXT,
                    continuation_request_id TEXT,
                    final_text TEXT,
                    PRIMARY KEY(tenant_id, agent_session_id, turn_id)
                )
                """
            )
            turn_columns = {
                row[1] for row in self._connection.execute("PRAGMA table_info(turns)")
            }
            if "provider_response_id" not in turn_columns:
                self._connection.execute(
                    "ALTER TABLE turns ADD COLUMN provider_response_id TEXT"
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
        session_epoch: int = 1,
    ) -> None:
        if not all((tenant_id, session_id, actor_name, actor_uid, actor_url)):
            raise ValueError("complete tenant, session, actor, and URL are required")
        if actor_generation < 1 or session_epoch < 1:
            raise ValueError("actor generation and session epoch must be positive")
        with self._database_lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO sessions(
                    tenant_id, agent_session_id, actor_name, actor_uid,
                    actor_generation, session_epoch, actor_url, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
                ON CONFLICT(tenant_id, agent_session_id) DO UPDATE SET
                    actor_name=excluded.actor_name,
                    actor_uid=excluded.actor_uid,
                    actor_generation=excluded.actor_generation,
                    session_epoch=excluded.session_epoch,
                    actor_url=excluded.actor_url,
                    status='active'
                """,
                (
                    tenant_id,
                    session_id,
                    actor_name,
                    actor_uid,
                    actor_generation,
                    session_epoch,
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
            current["session_epoch"],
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
        output = require_final_text(
            self._inference(tenant_id, session_id, request_id, prompt)
        )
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

    def run_tool_turn(
        self,
        tenant_id: str,
        session_id: str,
        prompt: str,
        turn_id: str | None = None,
        *,
        fault: str = "",
        retry_connection_loss: bool = False,
        after_tool_result: AfterToolResult | None = None,
        interrupt_after_tool_result: bool = False,
    ) -> dict[str, Any]:
        """Run inference -> validated tool -> continuation as one causal turn."""
        with self._session_lock(tenant_id, session_id):
            return self._run_tool_turn(
                tenant_id,
                session_id,
                prompt,
                turn_id,
                fault=fault,
                retry_connection_loss=retry_connection_loss,
                after_tool_result=after_tool_result,
                interrupt_after_tool_result=interrupt_after_tool_result,
            )

    def _run_tool_turn(
        self,
        tenant_id: str,
        session_id: str,
        prompt: str,
        turn_id: str | None,
        *,
        fault: str,
        retry_connection_loss: bool,
        after_tool_result: AfterToolResult | None,
        interrupt_after_tool_result: bool,
    ) -> dict[str, Any]:
        mapping = self._resolve(tenant_id, session_id)
        turn_id = turn_id or str(uuid.uuid4())
        first_request_id = str(uuid.uuid4())
        self._start_turn_record(
            tenant_id, session_id, turn_id, prompt, first_request_id
        )
        emit(
            "turn_started",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            session_epoch=mapping["session_epoch"],
            turn_id=turn_id,
        )
        self._append_history(tenant_id, session_id, turn_id, "user", prompt)
        emit(
            "inference_submitted",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
            inference_request_id=first_request_id,
            inference_phase="tool-selection",
        )
        inference_response = self._inference(
            tenant_id, session_id, first_request_id, prompt
        )
        emit(
            "inference_completed",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
            inference_request_id=first_request_id,
            inference_phase="tool-selection",
        )
        normalized_response = normalize_response(inference_response)
        call = require_single_tool_call(normalized_response)
        call_json = json.dumps(
            {
                "tool_call_id": call.tool_call_id,
                "name": call.name,
                "arguments": call.arguments,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        self._append_history(
            tenant_id, session_id, turn_id, "assistant_tool_call", call_json
        )
        self._update_turn_record(
            tenant_id,
            session_id,
            turn_id,
            status="tool_selected",
            tool_call_json=call_json,
            provider_response_id=normalized_response.provider_response_id,
        )
        emit(
            "model_tool_call_completed",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            session_epoch=mapping["session_epoch"],
            turn_id=turn_id,
            tool_call_id=call.tool_call_id,
            inference_request_id=first_request_id,
            tool_name=call.name,
        )
        emit(
            "tool_call_validated",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            session_epoch=mapping["session_epoch"],
            turn_id=turn_id,
            tool_call_id=call.tool_call_id,
            inference_request_id=first_request_id,
            tool_name=call.name,
        )
        tool_result = self.execute_tool(
            tenant_id,
            session_id,
            turn_id,
            call.tool_call_id,
            call.name,
            call.arguments,
            expected_generation=mapping["actor_generation"],
            expected_session_epoch=mapping["session_epoch"],
            fault=fault,
            retry_connection_loss=retry_connection_loss,
        )
        tool_json = json.dumps(tool_result, sort_keys=True, separators=(",", ":"))
        self._append_history(tenant_id, session_id, turn_id, "tool", tool_json)
        self._update_turn_record(
            tenant_id,
            session_id,
            turn_id,
            status="tool_result_committed",
            tool_result_json=tool_json,
        )
        if after_tool_result is not None:
            after_tool_result(
                tenant_id, session_id, turn_id, call.tool_call_id, tool_result
            )
        if interrupt_after_tool_result:
            emit(
                "external_loop_crash_injected",
                "external-loop",
                tenant_id=tenant_id,
                agent_session_id=session_id,
                session_epoch=mapping["session_epoch"],
                turn_id=turn_id,
                tool_call_id=call.tool_call_id,
            )
            raise InjectedExternalLoopCrash(
                "injected interruption after durable tool result"
            )
        return self._continue_tool_turn(
            mapping,
            tenant_id,
            session_id,
            turn_id,
            call.tool_call_id,
            tool_result,
            first_request_id,
            normalized_response.provider_response_id,
        )

    def resume_tool_turn(
        self, tenant_id: str, session_id: str, turn_id: str
    ) -> dict[str, Any]:
        """Continue a turn whose tool result survived an external-loop restart."""
        with self._session_lock(tenant_id, session_id):
            mapping = self._resolve(tenant_id, session_id)
            with self._database_lock:
                row = self._connection.execute(
                    """
                    SELECT * FROM turns
                    WHERE tenant_id=? AND agent_session_id=? AND turn_id=?
                    """,
                    (tenant_id, session_id, turn_id),
                ).fetchone()
            if row is None:
                raise LookupError(f"unknown turn: {tenant_id}/{session_id}/{turn_id}")
            if row["status"] != "tool_result_committed":
                raise RuntimeError(f"turn cannot resume from status {row['status']!r}")
            call = json.loads(row["tool_call_json"])
            tool_result = json.loads(row["tool_result_json"])
            emit(
                "turn_recovered",
                "external-loop",
                tenant_id=tenant_id,
                agent_session_id=session_id,
                session_epoch=mapping["session_epoch"],
                turn_id=turn_id,
                tool_call_id=call["tool_call_id"],
            )
            return self._continue_tool_turn(
                mapping,
                tenant_id,
                session_id,
                turn_id,
                call["tool_call_id"],
                tool_result,
                row["first_request_id"],
                row["provider_response_id"],
            )

    def _continue_tool_turn(
        self,
        mapping: sqlite3.Row,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        tool_call_id: str,
        tool_result: dict[str, Any],
        first_request_id: str,
        provider_response_id: str | None,
    ) -> dict[str, Any]:
        tool_json = json.dumps(tool_result, sort_keys=True, separators=(",", ":"))
        continuation_request_id = str(uuid.uuid4())
        self._update_turn_record(
            tenant_id,
            session_id,
            turn_id,
            status="continuation_submitted",
            continuation_request_id=continuation_request_id,
        )
        emit(
            "continuation_inference_submitted",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
            inference_request_id=continuation_request_id,
            inference_phase="continuation",
            tool_call_id=tool_call_id,
        )
        output = require_final_text(
            self._inference(
                tenant_id,
                session_id,
                continuation_request_id,
                encode_tool_result_prompt(
                    tool_result, tool_call_id, provider_response_id
                ),
            )
        )
        self._append_history(tenant_id, session_id, turn_id, "assistant", output)
        self._update_turn_record(
            tenant_id,
            session_id,
            turn_id,
            status="completed",
            final_text=output,
        )
        emit(
            "inference_completed",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            turn_id=turn_id,
            inference_request_id=continuation_request_id,
            inference_phase="continuation",
            tool_call_id=tool_call_id,
        )
        emit(
            "turn_completed",
            "external-loop",
            tenant_id=tenant_id,
            agent_session_id=session_id,
            session_epoch=mapping["session_epoch"],
            turn_id=turn_id,
            tool_call_id=tool_call_id,
            continuation_request_id=continuation_request_id,
        )
        return {
            "turn_id": turn_id,
            "tool_call_id": tool_call_id,
            "first_request_id": first_request_id,
            "continuation_request_id": continuation_request_id,
            "tool_result": tool_result,
            "output": output,
        }

    def read_turn(
        self, tenant_id: str, session_id: str, turn_id: str
    ) -> dict[str, Any]:
        with self._database_lock:
            row = self._connection.execute(
                """
                SELECT * FROM turns
                WHERE tenant_id=? AND agent_session_id=? AND turn_id=?
                """,
                (tenant_id, session_id, turn_id),
            ).fetchone()
        if row is None:
            raise LookupError(f"unknown turn: {tenant_id}/{session_id}/{turn_id}")
        return dict(row)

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
        expected_session_epoch: int | None = None,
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
            if (
                expected_session_epoch is not None
                and expected_session_epoch != mapping["session_epoch"]
            ):
                raise StaleMapping("caller used a stale session epoch")
            payload = {
                "tenant_id": tenant_id,
                "agent_session_id": session_id,
                "actor_name": mapping["actor_name"],
                "actor_uid": mapping["actor_uid"],
                "actor_generation": mapping["actor_generation"],
                "session_epoch": mapping["session_epoch"],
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
            except (OSError, HTTPStatusError) as error:
                retryable_status = isinstance(
                    error, HTTPStatusError
                ) and error.status in {
                    502,
                    503,
                    504,
                }
                if not retry_connection_loss or (
                    isinstance(error, HTTPStatusError) and not retryable_status
                ):
                    raise
                payload["attempt"] = 2
                payload.pop("fault", None)
                emit(
                    "tool_dispatch_requested",
                    "external-loop",
                    **self._event_identity(payload),
                    tool_name=tool_name,
                    retry_reason=(
                        f"http_{error.status}"
                        if isinstance(error, HTTPStatusError)
                        else type(error).__name__
                    ),
                )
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

    def _start_turn_record(
        self,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        prompt: str,
        first_request_id: str,
    ) -> None:
        with self._database_lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO turns(
                    tenant_id, agent_session_id, turn_id, status,
                    prompt, first_request_id
                ) VALUES (?, ?, ?, 'started', ?, ?)
                """,
                (tenant_id, session_id, turn_id, prompt, first_request_id),
            )

    def _update_turn_record(
        self,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        *,
        status: str,
        **fields: str,
    ) -> None:
        allowed = {
            "tool_call_json",
            "tool_result_json",
            "provider_response_id",
            "continuation_request_id",
            "final_text",
        }
        if not set(fields) <= allowed:
            raise ValueError("unsupported turn record field")
        assignments = ["status=?", *(f"{name}=?" for name in fields)]
        values = [status, *fields.values(), tenant_id, session_id, turn_id]
        with self._database_lock, self._connection:
            updated = self._connection.execute(
                f"""
                UPDATE turns SET {", ".join(assignments)}
                WHERE tenant_id=? AND agent_session_id=? AND turn_id=?
                """,
                values,
            )
        if updated.rowcount != 1:
            raise LookupError(f"unknown turn: {tenant_id}/{session_id}/{turn_id}")

    def _session_lock(self, tenant_id: str, session_id: str) -> threading.RLock:
        key = (tenant_id, session_id)
        with self._session_locks_lock:
            return self._session_locks.setdefault(key, threading.RLock())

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
                "session_epoch",
                "turn_id",
                "tool_call_id",
                "attempt",
            )
        }
