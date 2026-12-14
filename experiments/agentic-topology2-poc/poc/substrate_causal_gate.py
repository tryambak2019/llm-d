"""Run the deterministic causal gate through real Agent Substrate actors."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Any

from .external_loop import (
    ExternalLoop,
    InjectedExternalLoopCrash,
    StaleMapping,
    UnknownSession,
)
from .httpjson import request_json
from .lifecycle import load_events, summarize_trial
from .protocol import InferenceResponse, ScriptedToolInference, ToolCall
from .substrate_experiment import (
    BackgroundProcess,
    actor_metadata,
    collect_lifecycle_logs,
    now,
    run_checked,
    stamp,
    suspend_all,
    wait_ready,
)


def _load_json_lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _event_time(record: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(record["wall_time"]))


def _actor_logs(ate_cli: str, context: str, atespace: str, actor_name: str) -> str:
    return run_checked(
        [
            ate_cli,
            "--context",
            context,
            "logs",
            "actor",
            actor_name,
            "-a",
            atespace,
            "--source",
            "containers",
        ]
    )


def _actor_events(raw: str, turn_id: str) -> list[dict[str, Any]]:
    records = []
    for line in raw.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            record = json.loads(line[start:])
        except json.JSONDecodeError:
            continue
        if record.get("turn_id") == turn_id:
            records.append(record)
    return records


def _first_event(
    records: list[dict[str, Any]], name: str, **matches: Any
) -> dict[str, Any] | None:
    for record in records:
        if record.get("event") == name and all(
            record.get(key) == value for key, value in matches.items()
        ):
            return record
    return None


def run(
    output_dir: Path,
    *,
    actors: int,
    actor_prefix: str,
    atespace: str,
    ate_cli: str,
    substrate_source: Path,
    context: str,
    actor_port_base: int,
    inference: Any | None = None,
    record_response_text: bool = True,
    stage: str = "real-substrate-causal-gate",
    scope: str = (
        "typed deterministic inference -> validated dispatch -> real Agent "
        "Substrate actor -> durable result -> continuation; no LLM or GPU"
    ),
) -> dict[str, Any]:
    if actors < 2:
        raise ValueError("at least two actors are required for independent faults")
    output_dir.mkdir(parents=True, exist_ok=True)
    events_path = output_dir / "events.jsonl"
    events_path.unlink(missing_ok=True)
    database = output_dir / "external-loop.sqlite"
    for suffix in ("", "-shm", "-wal"):
        (Path(str(database) + suffix)).unlink(missing_ok=True)
        (Path(str(output_dir / "invalid-loop.sqlite") + suffix)).unlink(missing_ok=True)

    previous_event_log = os.environ.get("TOPOLOGY2_EVENT_LOG")
    os.environ["TOPOLOGY2_EVENT_LOG"] = str(events_path)
    actor_names = [f"{actor_prefix}-{number}" for number in range(1, actors + 1)]
    metadata = {
        actor: actor_metadata(ate_cli, context, atespace, actor)
        for actor in actor_names
    }
    actor_urls = {
        actor: f"http://127.0.0.1:{actor_port_base + index}"
        for index, actor in enumerate(actor_names, start=1)
    }
    actor_log_records: dict[str, str] = {}
    actor_log_lock = threading.Lock()
    run_id = f"substrate-causal-{time.time_ns()}"
    crash_actor = actor_names[1]
    reply_loss_actor = actor_names[0]
    loop: ExternalLoop | None = None

    try:
        with ExitStack() as stack:
            processes: dict[str, BackgroundProcess] = {}
            for index, actor in enumerate(actor_names, start=1):
                process = stack.enter_context(
                    BackgroundProcess(
                        [
                            ate_cli,
                            "--context",
                            context,
                            "proxy",
                            "actor",
                            actor,
                            f"{actor_port_base + index}:8080",
                            "-a",
                            atespace,
                        ]
                    )
                )
                processes[actor] = process

            selected_inference = inference or ScriptedToolInference()
            loop = ExternalLoop(str(database), selected_inference)
            for actor in actor_names:
                wait_ready(f"{actor_urls[actor]}/readyz", processes[actor])
                loop.register_session(
                    atespace,
                    actor,
                    actor,
                    metadata[actor]["actor_uid"],
                    1,
                    actor_urls[actor],
                    1,
                )

            def counts(actor: str) -> dict[str, int]:
                _, body = request_json(
                    "GET", f"{actor_urls[actor]}/v1/debug/counts", timeout=30
                )
                return {
                    key: int(body[key]) for key in ("operations", "effects", "attempts")
                }

            counts_before_negative = {actor: counts(actor) for actor in actor_names}

            def malformed(*_: str) -> InferenceResponse:
                return InferenceResponse(
                    tool_calls=(
                        ToolCall("invalid-call", "state_put", {"key": "missing"}),
                    )
                )

            invalid_loop = ExternalLoop(
                str(output_dir / "invalid-loop.sqlite"), malformed
            )
            try:
                invalid_loop.register_session(
                    atespace,
                    actor_names[0],
                    actor_names[0],
                    metadata[actor_names[0]]["actor_uid"],
                    1,
                    actor_urls[actor_names[0]],
                    1,
                )
                malformed_rejected = False
                try:
                    invalid_loop.run_tool_turn(
                        atespace,
                        actor_names[0],
                        "malformed",
                        f"{run_id}-invalid",
                    )
                except ValueError:
                    malformed_rejected = True
            finally:
                invalid_loop.close()

            wrong_tenant_rejected = False
            try:
                loop.execute_tool(
                    "wrong-tenant",
                    actor_names[0],
                    "wrong-turn",
                    "wrong-call",
                    "state_put",
                    {"key": "bad", "value": True},
                )
            except UnknownSession:
                wrong_tenant_rejected = True
            stale_epoch_rejected = False
            try:
                loop.execute_tool(
                    atespace,
                    actor_names[0],
                    "stale-turn",
                    "stale-call",
                    "state_put",
                    {"key": "bad", "value": True},
                    expected_session_epoch=0,
                )
            except StaleMapping:
                stale_epoch_rejected = True

            counts_after_negative = {actor: counts(actor) for actor in actor_names}
            negative_controls_no_effect = (
                counts_before_negative == counts_after_negative
            )
            suspend_all(ate_cli, context, atespace, actor_names)
            started_at = now()

            def after_result(
                tenant_id: str,
                session_id: str,
                turn_id: str,
                tool_call_id: str,
                result: dict[str, Any],
            ) -> None:
                del tenant_id, tool_call_id, result
                raw = _actor_logs(ate_cli, context, atespace, session_id)
                with actor_log_lock:
                    actor_log_records[session_id] = raw
                suspend_all(ate_cli, context, atespace, [session_id])

            def exercise(actor: str) -> dict[str, Any]:
                number = actor.rsplit("-", 1)[-1]
                turn_id = f"{run_id}-{number}"
                try:
                    result = loop.run_tool_turn(
                        atespace,
                        actor,
                        (
                            "Call state_put exactly once with key 'workspace' and "
                            f"value 'value-{number}'. Do not answer before calling it."
                        ),
                        turn_id,
                        fault=(
                            "after_commit_drop_reply"
                            if actor == reply_loss_actor
                            else ""
                        ),
                        retry_connection_loss=actor == reply_loss_actor,
                        after_tool_result=after_result,
                        interrupt_after_tool_result=actor == crash_actor,
                    )
                    return {"actor": actor, "turn_id": turn_id, "result": result}
                except InjectedExternalLoopCrash:
                    return {"actor": actor, "turn_id": turn_id, "interrupted": True}

            with ThreadPoolExecutor(max_workers=actors) as executor:
                raw_results = list(executor.map(exercise, actor_names))

            loop.close()
            loop = ExternalLoop(str(database), selected_inference)
            crash_turn_id = next(
                record["turn_id"]
                for record in raw_results
                if record["actor"] == crash_actor
            )
            recovered = loop.resume_tool_turn(
                atespace,
                crash_actor,
                crash_turn_id,
            )
            for record in raw_results:
                if record["actor"] == crash_actor:
                    record["result"] = recovered
                    record["recovered_after_restart"] = True

            application_completed_at = now()
            per_actor = []
            counts_after: dict[str, dict[str, int]] = {}
            for record in raw_results:
                actor = record["actor"]
                _, state = request_json(
                    "GET", f"{actor_urls[actor]}/v1/state/workspace", timeout=30
                )
                counts_after[actor] = counts(actor)
                history = loop.read_history(atespace, actor)
                turn = loop.read_turn(atespace, actor, record["turn_id"])
                delta = {
                    key: counts_after[actor][key] - counts_after_negative[actor][key]
                    for key in counts_after[actor]
                }
                actor_result = {
                    "actor": actor,
                    "actor_uid": metadata[actor]["actor_uid"],
                    "turn_id": record["turn_id"],
                    "tool_call_id": record["result"]["tool_call_id"],
                    "tool_result_duplicate": record["result"]["tool_result"][
                        "duplicate"
                    ],
                    "recovered_after_restart": bool(
                        record.get("recovered_after_restart")
                    ),
                    "history_roles": [item["role"] for item in history],
                    "turn_status": turn["status"],
                    "stored_state": state,
                    "operation_delta": delta,
                }
                if record_response_text:
                    actor_result["continuation_output"] = record["result"]["output"]
                per_actor.append(actor_result)

            suspend_all(ate_cli, context, atespace, actor_names)
            ended_at = now()
            loop.close()
            loop = None

        lifecycle_text = collect_lifecycle_logs(context, started_at)
        (output_dir / "substrate-lifecycle.jsonl").write_text(lifecycle_text)
        for actor, raw in actor_log_records.items():
            (output_dir / f"{actor}-container.log").write_text(raw)

        lifecycle_events = load_events(lifecycle_text.splitlines())
        lifecycle_summary = summarize_trial(
            lifecycle_events,
            set(actor_names),
            started_at,
            started_at,
            ended_at,
        )
        application_events = _load_json_lines(events_path)
        failures: list[str] = []
        expected_roles = ["user", "assistant_tool_call", "tool", "assistant"]
        required_sequence = [
            "turn_started",
            "inference_submitted",
            "inference_completed",
            "model_tool_call_completed",
            "tool_call_validated",
            "tool_dispatch_requested",
            "tool_result_returned",
            "continuation_inference_submitted",
            "inference_completed",
            "turn_completed",
        ]

        for record in per_actor:
            actor = record["actor"]
            turn_id = record["turn_id"]
            tool_call_id = record["tool_call_id"]
            app = sorted(
                [
                    event
                    for event in application_events
                    if event.get("turn_id") == turn_id
                ],
                key=lambda event: int(event["monotonic_ns"]),
            )
            names = [event["event"] for event in app]
            position = 0
            for required in required_sequence:
                try:
                    position = names.index(required, position) + 1
                except ValueError:
                    failures.append(f"{actor}: missing or reordered {required}")
                    break

            validated = _first_event(app, "tool_call_validated")
            continuation = _first_event(app, "continuation_inference_submitted")
            actor_effects = [
                event
                for event in _actor_events(actor_log_records.get(actor, ""), turn_id)
                if event.get("event") == "tool_effect_committed"
                and event.get("tool_call_id") == tool_call_id
            ]
            actor_lifecycle = [
                event
                for event in lifecycle_events
                if event.actor_name == actor
                and started_at <= event.timestamp <= ended_at
            ]
            wakes = [
                event
                for event in actor_lifecycle
                if event.state in {"resuming", "running"}
            ]
            suspends = [
                event for event in actor_lifecycle if event.state == "suspended"
            ]
            if validated is None or continuation is None:
                failures.append(f"{actor}: causal boundary event missing")
            else:
                if any(event.timestamp < _event_time(validated) for event in wakes):
                    failures.append(f"{actor}: actor woke before validation")
                if not any(
                    event.timestamp <= _event_time(continuation) for event in suspends
                ):
                    failures.append(
                        f"{actor}: actor was not suspended before continuation"
                    )
            if len(actor_effects) != 1:
                failures.append(f"{actor}: expected one authoritative effect event")
            if not wakes:
                failures.append(f"{actor}: no authoritative wake transition")
            if not suspends:
                failures.append(f"{actor}: no authoritative suspended transition")
            if any(event.actor_uid != record["actor_uid"] for event in actor_lifecycle):
                failures.append(f"{actor}: lifecycle UID mismatch")
            if record["history_roles"] != expected_roles:
                failures.append(f"{actor}: incomplete causal history")
            if record["turn_status"] != "completed":
                failures.append(f"{actor}: durable turn is not completed")
            expected_value = f"value-{actor.rsplit('-', 1)[-1]}"
            if record["stored_state"].get("value") != expected_value:
                failures.append(f"{actor}: durable state mismatch")
            if record["operation_delta"]["operations"] != 1:
                failures.append(f"{actor}: operation count is not one")
            if record["operation_delta"]["effects"] != 1:
                failures.append(f"{actor}: effect count is not one")
            expected_attempts = 2 if actor == reply_loss_actor else 1
            if record["operation_delta"]["attempts"] != expected_attempts:
                failures.append(f"{actor}: attempt count mismatch")

        if not malformed_rejected or not negative_controls_no_effect:
            failures.append("malformed call changed actor operation counts")
        if not wrong_tenant_rejected:
            failures.append("wrong tenant was not rejected")
        if not stale_epoch_rejected:
            failures.append("stale session epoch was not rejected")
        reply_result = next(
            record for record in per_actor if record["actor"] == reply_loss_actor
        )
        if not reply_result["tool_result_duplicate"]:
            failures.append("lost reply did not replay the committed result")
        crash_result = next(
            record for record in per_actor if record["actor"] == crash_actor
        )
        if not crash_result["recovered_after_restart"]:
            failures.append("interrupted turn did not recover after restart")
        if not lifecycle_summary["valid"]:
            failures.extend(str(error) for error in lifecycle_summary["errors"])

        evidence = {
            "schema_version": 1,
            "stage": stage,
            "scope": scope,
            "source": {
                "llm_d_commit": run_checked(["git", "rev-parse", "HEAD"]).strip(),
                "agent_substrate_commit": run_checked(
                    [
                        "git",
                        "-C",
                        str(substrate_source),
                        "rev-parse",
                        "HEAD",
                    ]
                ).strip(),
            },
            "started_at": stamp(started_at),
            "application_completed_at": stamp(application_completed_at),
            "ended_at": stamp(ended_at),
            "actor_count": actors,
            "run_id": run_id,
            "actors": metadata,
            "results": per_actor,
            "negative_controls": {
                "malformed_rejected_before_dispatch": malformed_rejected,
                "wrong_tenant_rejected": wrong_tenant_rejected,
                "stale_session_epoch_rejected": stale_epoch_rejected,
                "operation_counts_unchanged": negative_controls_no_effect,
            },
            "reply_loss_actor": reply_loss_actor,
            "restart_recovery_actor": crash_actor,
            "lifecycle": lifecycle_summary,
            "failures": failures,
            "status": "passed" if not failures else "failed",
        }
        (output_dir / "substrate-causal-gate.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n"
        )
        if failures:
            raise RuntimeError(f"Substrate causal gate failed: {failures}")
        return evidence
    finally:
        if loop is not None:
            loop.close()
        try:
            suspend_all(ate_cli, context, atespace, actor_names)
        except subprocess.CalledProcessError as error:
            print(f"actor cleanup failed: {error}", file=sys.stderr)
        if previous_event_log is None:
            os.environ.pop("TOPOLOGY2_EVENT_LOG", None)
        else:
            os.environ["TOPOLOGY2_EVENT_LOG"] = previous_event_log


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actors", type=int, default=5)
    parser.add_argument("--actor-prefix", default="topology2-agent")
    parser.add_argument("--atespace", default="llm-d-agentic-topology2")
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--kube-context", default="kind-llmd-agentic-poc")
    parser.add_argument("--actor-port-base", type=int, default=8400)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/substrate-causal-gate")
    )
    args = parser.parse_args()
    evidence = run(
        args.output_dir,
        actors=args.actors,
        actor_prefix=args.actor_prefix,
        atespace=args.atespace,
        ate_cli=args.ate_cli,
        substrate_source=args.substrate_source,
        context=args.kube_context,
        actor_port_base=args.actor_port_base,
    )
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
