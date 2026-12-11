"""Run the deterministic five-session Topology 2 protocol gate."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .external_loop import ExternalLoop, StaleMapping, UnknownSession
from .tool_actor import ToolActorService, make_server


class RunningActor:
    def __init__(self, service: ToolActorService):
        self.service = service
        self.server = make_server("127.0.0.1", 0, service)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()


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
    started = time.monotonic()
    started_at = _stamp()

    try:
        with tempfile.TemporaryDirectory(prefix="topology2-gate-") as temporary:
            root = Path(temporary)
            loop = ExternalLoop(str(root / "external-loop.sqlite"))
            actors: list[ToolActorService] = []
            session_records: list[dict[str, Any]] = []
            try:
                with ExitStack() as stack:
                    for number in range(1, sessions + 1):
                        session_id = f"session-{number}"
                        actor_name = f"tool-actor-{number}"
                        actor_uid = f"p0-uid-{number}"
                        service = ToolActorService(
                            str(root / f"actor-{number}.sqlite"),
                            "tenant-p0",
                            session_id,
                            actor_name,
                            actor_uid,
                            1,
                        )
                        actor_url = stack.enter_context(RunningActor(service))
                        actors.append(service)
                        loop.register_session(
                            "tenant-p0",
                            session_id,
                            actor_name,
                            actor_uid,
                            1,
                            actor_url,
                        )
                        session_records.append(
                            {
                                "session_id": session_id,
                                "actor_name": actor_name,
                                "actor_uid": actor_uid,
                                "actor_generation": 1,
                            }
                        )

                    def exercise(number: int) -> dict[str, Any]:
                        session_id = f"session-{number}"
                        qa = loop.run_qa(
                            "tenant-p0",
                            session_id,
                            f"question-{number}",
                            f"qa-{number}",
                        )
                        history = loop.read_history("tenant-p0", session_id)
                        no_wake_operations = actors[number - 1].operation_counts()[
                            "operations"
                        ]
                        written = loop.execute_tool(
                            "tenant-p0",
                            session_id,
                            f"tool-turn-{number}",
                            f"put-{number}",
                            "state_put",
                            {"key": "workspace", "value": f"value-{number}"},
                        )
                        replayed = loop.execute_tool(
                            "tenant-p0",
                            session_id,
                            f"tool-turn-{number}",
                            f"put-{number}",
                            "state_put",
                            {"key": "workspace", "value": f"value-{number}"},
                        )
                        read = loop.execute_tool(
                            "tenant-p0",
                            session_id,
                            f"read-turn-{number}",
                            f"get-{number}",
                            "state_get",
                            {"key": "workspace"},
                        )
                        return {
                            "session_id": session_id,
                            "qa_output_present": bool(qa["output"]),
                            "history_entries": len(history),
                            "operations_after_qa_and_history": no_wake_operations,
                            "write_version": written["version"],
                            "duplicate_replayed": replayed["duplicate"],
                            "read_value": read["value"],
                            "counts": actors[number - 1].operation_counts(),
                        }

                    with ThreadPoolExecutor(max_workers=sessions) as executor:
                        results = list(executor.map(exercise, range(1, sessions + 1)))

                    fault_result = loop.execute_tool(
                        "tenant-p0",
                        "session-1",
                        "fault-turn",
                        "fault-put",
                        "state_put",
                        {"key": "fault", "value": "committed-once"},
                        fault="after_commit_drop_reply",
                        retry_connection_loss=True,
                    )
                    wrong_tenant_rejected = False
                    try:
                        loop.execute_tool(
                            "other-tenant",
                            "session-1",
                            "bad-turn",
                            "bad-tool",
                            "state_put",
                            {"key": "bad", "value": True},
                        )
                    except UnknownSession:
                        wrong_tenant_rejected = True
                    stale_generation_rejected = False
                    try:
                        loop.execute_tool(
                            "tenant-p0",
                            "session-1",
                            "stale-turn",
                            "stale-tool",
                            "state_put",
                            {"key": "stale", "value": True},
                            expected_generation=0,
                        )
                    except StaleMapping:
                        stale_generation_rejected = True

                    failures = []
                    for result in results:
                        if result["operations_after_qa_and_history"] != 0:
                            failures.append(
                                f"{result['session_id']}: history woke actor"
                            )
                        if result["history_entries"] != 2:
                            failures.append(
                                f"{result['session_id']}: incomplete history"
                            )
                        if not result["duplicate_replayed"]:
                            failures.append(
                                f"{result['session_id']}: duplicate not replayed"
                            )
                        if (
                            result["read_value"]
                            != f"value-{result['session_id'].split('-')[-1]}"
                        ):
                            failures.append(f"{result['session_id']}: state mismatch")
                        if result["counts"]["effects"] != 1:
                            failures.append(f"{result['session_id']}: duplicate effect")
                    if not fault_result["duplicate"]:
                        failures.append("lost reply did not replay committed result")
                    if actors[0].operation_counts()["effects"] != 2:
                        failures.append("lost reply created an unexpected effect count")
                    if not wrong_tenant_rejected:
                        failures.append("wrong tenant was not rejected")
                    if not stale_generation_rejected:
                        failures.append("stale generation was not rejected")

                    evidence = {
                        "schema_version": 1,
                        "stage": "deterministic-protocol-gate",
                        "scope": "external-loop and transactional tool protocol; no Substrate lifecycle and no LLM",
                        "started_at": started_at,
                        "finished_at": _stamp(),
                        "elapsed_seconds": round(time.monotonic() - started, 6),
                        "session_count": sessions,
                        "sessions": session_records,
                        "results": results,
                        "fault_after_commit_replayed": bool(fault_result["duplicate"]),
                        "wrong_tenant_rejected": wrong_tenant_rejected,
                        "stale_generation_rejected": stale_generation_rejected,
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

    (output_dir / "protocol-gate.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    )
    if evidence["status"] != "passed":
        raise RuntimeError(f"protocol gate failed: {evidence['failures']}")
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sessions", type=int, default=5)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/protocol-gate")
    )
    args = parser.parse_args()
    evidence = run(args.output_dir, args.sessions)
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
