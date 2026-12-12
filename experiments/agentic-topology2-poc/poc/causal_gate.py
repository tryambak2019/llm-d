"""Run the deterministic model-output-to-tool-to-continuation gate."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .external_loop import ExternalLoop, StaleMapping, UnknownSession
from .protocol import InferenceResponse, ScriptedToolInference, ToolCall
from .protocol_gate import RunningActor
from .tool_actor import ToolActorService


def _stamp() -> str:
    return datetime.now(UTC).isoformat()


def run(output_dir: Path, sessions: int = 5) -> dict[str, Any]:
    if sessions < 1:
        raise ValueError("sessions must be positive")
    output_dir.mkdir(parents=True, exist_ok=True)
    events_path = output_dir / "events.jsonl"
    events_path.unlink(missing_ok=True)
    previous_event_log = os.environ.get("TOPOLOGY2_EVENT_LOG")
    os.environ["TOPOLOGY2_EVENT_LOG"] = str(events_path)
    started_at = _stamp()
    started = time.monotonic()

    try:
        with tempfile.TemporaryDirectory(prefix="topology2-causal-") as temporary:
            root = Path(temporary)
            loop = ExternalLoop(
                str(root / "external-loop.sqlite"), ScriptedToolInference()
            )
            actors: list[ToolActorService] = []
            actor_urls: list[str] = []
            try:
                with ExitStack() as stack:
                    for number in range(1, sessions + 1):
                        service = ToolActorService(
                            str(root / f"actor-{number}.sqlite"),
                            "tenant-p0",
                            f"session-{number}",
                            f"tool-actor-{number}",
                            f"p0-uid-{number}",
                            1,
                            1,
                        )
                        actor_url = stack.enter_context(RunningActor(service))
                        actors.append(service)
                        actor_urls.append(actor_url)
                        loop.register_session(
                            "tenant-p0",
                            f"session-{number}",
                            f"tool-actor-{number}",
                            f"p0-uid-{number}",
                            1,
                            actor_url,
                            1,
                        )

                    def exercise(number: int) -> dict[str, Any]:
                        session_id = f"session-{number}"
                        result = loop.run_tool_turn(
                            "tenant-p0",
                            session_id,
                            f"store workspace value for {session_id}",
                            f"causal-turn-{number}",
                            fault="after_commit_drop_reply" if number == 1 else "",
                            retry_connection_loss=number == 1,
                        )
                        history = loop.read_history("tenant-p0", session_id)
                        counts = actors[number - 1].operation_counts()
                        return {
                            "session_id": session_id,
                            "tool_call_id": result["tool_call_id"],
                            "tool_result_duplicate": result["tool_result"]["duplicate"],
                            "continuation_output": result["output"],
                            "history_roles": [entry["role"] for entry in history],
                            "stored_state": actors[number - 1].get_state("workspace"),
                            "counts": counts,
                        }

                    with ThreadPoolExecutor(max_workers=sessions) as executor:
                        results = list(executor.map(exercise, range(1, sessions + 1)))

                    before_invalid = actors[0].operation_counts()

                    def malformed(*_: str) -> InferenceResponse:
                        return InferenceResponse(
                            tool_calls=(
                                ToolCall(
                                    "bad-call", "state_put", {"key": "missing-value"}
                                ),
                            )
                        )

                    invalid_loop = ExternalLoop(
                        str(root / "invalid-loop.sqlite"), malformed
                    )
                    try:
                        invalid_loop.register_session(
                            "tenant-p0",
                            "session-1",
                            "tool-actor-1",
                            "p0-uid-1",
                            1,
                            actor_urls[0],
                            1,
                        )
                        malformed_rejected = False
                        try:
                            invalid_loop.run_tool_turn(
                                "tenant-p0", "session-1", "malformed", "invalid-turn"
                            )
                        except ValueError:
                            malformed_rejected = True
                    finally:
                        invalid_loop.close()
                    invalid_did_not_dispatch = (
                        actors[0].operation_counts() == before_invalid
                    )

                    wrong_tenant_rejected = False
                    try:
                        loop.execute_tool(
                            "other-tenant",
                            "session-1",
                            "bad-turn",
                            "bad-call",
                            "state_put",
                            {"key": "bad", "value": True},
                        )
                    except UnknownSession:
                        wrong_tenant_rejected = True
                    stale_epoch_rejected = False
                    try:
                        loop.execute_tool(
                            "tenant-p0",
                            "session-1",
                            "stale-turn",
                            "stale-call",
                            "state_put",
                            {"key": "stale", "value": True},
                            expected_session_epoch=0,
                        )
                    except StaleMapping:
                        stale_epoch_rejected = True

                    failures: list[str] = []
                    expected_roles = [
                        "user",
                        "assistant_tool_call",
                        "tool",
                        "assistant",
                    ]
                    for number, result in enumerate(results, 1):
                        if result["history_roles"] != expected_roles:
                            failures.append(
                                f"session-{number}: incomplete causal history"
                            )
                        if result["stored_state"]["value"] != f"value-{number}":
                            failures.append(f"session-{number}: state mismatch")
                        if result["counts"]["effects"] != 1:
                            failures.append(
                                f"session-{number}: effect count is not one"
                            )
                        expected_attempts = 2 if number == 1 else 1
                        if result["counts"]["attempts"] != expected_attempts:
                            failures.append(f"session-{number}: retry count mismatch")
                        if not result["continuation_output"].startswith("stored:"):
                            failures.append(f"session-{number}: continuation missing")
                    if not results[0]["tool_result_duplicate"]:
                        failures.append(
                            "lost reply did not replay the committed result"
                        )
                    if not malformed_rejected or not invalid_did_not_dispatch:
                        failures.append("malformed tool call reached an actor")
                    if not wrong_tenant_rejected:
                        failures.append("wrong tenant was not rejected")
                    if not stale_epoch_rejected:
                        failures.append("stale session epoch was not rejected")

                    evidence = {
                        "schema_version": 1,
                        "stage": "deterministic-causal-gate",
                        "scope": (
                            "typed scripted inference -> validated actor dispatch -> "
                            "durable tool result -> continuation; no LLM or Substrate lifecycle"
                        ),
                        "started_at": started_at,
                        "finished_at": _stamp(),
                        "elapsed_seconds": round(time.monotonic() - started, 6),
                        "session_count": sessions,
                        "results": results,
                        "malformed_rejected_before_dispatch": (
                            malformed_rejected and invalid_did_not_dispatch
                        ),
                        "wrong_tenant_rejected": wrong_tenant_rejected,
                        "stale_session_epoch_rejected": stale_epoch_rejected,
                        "failures": failures,
                        "status": "passed" if not failures else "failed",
                    }
            finally:
                loop.close()
    finally:
        if previous_event_log is None:
            os.environ.pop("TOPOLOGY2_EVENT_LOG", None)
        else:
            os.environ["TOPOLOGY2_EVENT_LOG"] = previous_event_log

    (output_dir / "causal-gate.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    )
    if evidence["status"] != "passed":
        raise RuntimeError(f"causal gate failed: {evidence['failures']}")
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sessions", type=int, default=5)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/causal-gate")
    )
    args = parser.parse_args()
    print(json.dumps(run(args.output_dir, args.sessions), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
