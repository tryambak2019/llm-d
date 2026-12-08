"""Run repeated paired five-actor lifecycle trials on a real Substrate cluster."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError

from .events import emit
from .httpjson import request_json
from .telemetry import analyze, load_events, write_csv


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def run_checked(command: list[str]) -> str:
    result = subprocess.run(command, check=True, text=True, capture_output=True)
    return result.stdout


class BackgroundProcess:
    def __init__(self, command: list[str]):
        self.command = command
        self.process: subprocess.Popen[bytes] | None = None

    def __enter__(self):
        self.process = subprocess.Popen(
            self.command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        return self

    def __exit__(self, *_):
        assert self.process is not None
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def wait_ready(
    url: str, processes: list[BackgroundProcess], timeout: float = 90
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for process in processes:
            if process.process is not None and process.process.poll() is not None:
                raise RuntimeError(
                    f"background process exited: {' '.join(process.command)}"
                )
        try:
            request_json("GET", url, timeout=1)
            return
        except (URLError, TimeoutError):
            time.sleep(0.25)
    raise TimeoutError(f"timed out waiting for {url}")


def suspend_all(ate_cli: str, context: str, atespace: str, actors: list[str]) -> None:
    def suspend(actor: str) -> None:
        run_checked(
            [
                ate_cli,
                "--context",
                context,
                "suspend",
                "actor",
                actor,
                "-a",
                atespace,
                "--mode=sync",
            ]
        )

    with ThreadPoolExecutor(max_workers=len(actors)) as executor:
        list(executor.map(suspend, actors))


def wait_for_results(
    broker_url: str, submitted: list[dict[str, object]], poll_ms: int
) -> list[dict[str, object]]:
    def wait_one(turn: dict[str, object]) -> dict[str, object]:
        while True:
            _, result = request_json(
                "GET", f"{broker_url}/v1/requests/{turn['request_id']}"
            )
            if result["status"] in {"completed", "failed"}:
                return result
            time.sleep(poll_ms / 1000)

    with ThreadPoolExecutor(max_workers=len(submitted)) as executor:
        return list(executor.map(wait_one, submitted))


def build_completion_evidence(
    submitted: list[dict[str, object]],
    notification_responses: list[list[dict[str, object]]],
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """Return serializable trial evidence from terminal notification responses."""
    if len(submitted) != len(notification_responses):
        raise ValueError(
            "submitted turns and notification responses must have equal length"
        )

    completed_turns = []
    all_responses = []
    for turn, responses in zip(submitted, notification_responses):
        if not responses:
            raise ValueError(f"turn has no notification response: {turn['turn_id']}")
        all_responses.extend(responses)
        terminal = responses[-1]
        completed_turns.append(
            {
                "actor": turn["actor"],
                "turn_id": turn["turn_id"],
                "request_id": turn["request_id"],
                "generation": turn["generation"],
                "status": terminal["status"],
                "completion_count": terminal["completion_count"],
                "result_present": "result" in terminal,
                "notification_attempts": len(responses),
                "duplicate_notifications": sum(
                    bool(response["duplicate"]) for response in responses
                ),
            }
        )

    request_ids = [str(turn["request_id"]) for turn in completed_turns]
    completion_counts = [int(turn["completion_count"]) for turn in completed_turns]
    evidence = {
        "submitted_turns": len(submitted),
        "unique_request_ids": len(set(request_ids)),
        "terminal_turns": sum(
            turn["status"] in {"completed", "failed"} for turn in completed_turns
        ),
        "successful_turns": sum(
            turn["status"] == "completed" for turn in completed_turns
        ),
        "failed_turns": sum(turn["status"] == "failed" for turn in completed_turns),
        "retrieved_results": sum(
            bool(turn["result_present"]) for turn in completed_turns
        ),
        "notification_attempts": len(all_responses),
        "duplicate_notifications": sum(
            bool(response["duplicate"]) for response in all_responses
        ),
        "duplicate_application_completions": sum(
            max(0, count - 1) for count in completion_counts
        ),
    }
    return completed_turns, evidence


def run_trial(
    arm: str,
    repetition: int,
    actors: list[str],
    actor_urls: dict[str, str],
    broker_url: str,
    delay_ms: int,
    poll_ms: int,
    ate_cli: str,
    context: str,
    atespace: str,
    duplicate_notifications: bool = False,
) -> dict[str, object]:
    suspend_all(ate_cli, context, atespace, actors)
    started_at = now()

    def submit(actor: str) -> dict[str, object]:
        turn_id = f"r{repetition}-{arm}-{actor}-{uuid.uuid4()}"
        _, response = request_json(
            "POST",
            f"{actor_urls[actor]}/v1/turns",
            {
                "turn_id": turn_id,
                "actor_name": actor,
                "delay_ms": delay_ms,
                "payload": {"prompt": "deterministic-mock"},
            },
            timeout=30,
        )
        return {"actor": actor, "turn_id": turn_id} | response

    with ThreadPoolExecutor(max_workers=len(actors)) as executor:
        submitted = list(executor.map(submit, actors))

    if arm == "completion-wake":
        suspend_all(ate_cli, context, atespace, actors)
    elif arm != "always-on":
        raise ValueError(f"unknown arm: {arm}")

    terminal_results = wait_for_results(broker_url, submitted, poll_ms)
    failed = [result for result in terminal_results if result["status"] != "completed"]
    if failed:
        suspend_all(ate_cli, context, atespace, actors)
        errors = [result.get("result", {}) for result in failed]
        raise RuntimeError(f"{len(failed)} inference request(s) failed: {errors}")

    def notify(turn: dict[str, object]) -> list[dict[str, object]]:
        responses = []
        attempts = 2 if duplicate_notifications else 1
        for attempt in range(1, attempts + 1):
            emit(
                "notification_attempted",
                "experiment-controller",
                str(turn["request_id"]),
                generation=turn["generation"],
                attempt=attempt,
            )
            _, response = request_json(
                "POST",
                f"{actor_urls[turn['actor']]}/v1/completions",
                {
                    "request_id": turn["request_id"],
                    "generation": turn["generation"],
                    "status": "completed",
                },
                timeout=30,
            )
            responses.append(response)
        return responses

    with ThreadPoolExecutor(max_workers=len(actors)) as executor:
        notification_responses = list(executor.map(notify, submitted))
    application_completed_at = now()
    completed, evidence = build_completion_evidence(submitted, notification_responses)
    if any(item["completion_count"] != 1 for item in completed):
        raise RuntimeError("a completion was not applied exactly once")
    if any(item["status"] != "completed" for item in completed):
        raise RuntimeError("one or more inference requests failed")
    if evidence["unique_request_ids"] != len(actors):
        raise RuntimeError("one or more actors shared a request ID")
    if evidence["retrieved_results"] != len(actors):
        raise RuntimeError("one or more actors did not retrieve a terminal result")
    if evidence["duplicate_application_completions"] != 0:
        raise RuntimeError("a duplicate application completion was observed")

    suspend_all(ate_cli, context, atespace, actors)
    ended_at = now()
    return {
        "repetition": repetition,
        "arm": arm,
        "actor_count": len(actors),
        "actors": actors,
        "delay_ms": delay_ms,
        "started_at": stamp(started_at),
        "application_completed_at": stamp(application_completed_at),
        "ended_at": stamp(ended_at),
        "application_latency_seconds": round(
            (application_completed_at - started_at).total_seconds(), 6
        ),
        "turns": completed,
        "evidence": evidence,
    }


def collect_lifecycle_logs(context: str, since: datetime) -> str:
    raw = run_checked(
        [
            "kubectl",
            "--context",
            context,
            "-n",
            "ate-system",
            "get",
            "pods",
            "-o",
            "json",
        ]
    )
    pods = [
        item["metadata"]["name"]
        for item in json.loads(raw)["items"]
        if item["metadata"]["name"].startswith("ate-api-server-")
    ]
    if not pods:
        raise RuntimeError("no ate-api-server pods found")
    records = []
    for pod in sorted(pods):
        output = run_checked(
            [
                "kubectl",
                "--context",
                context,
                "-n",
                "ate-system",
                "logs",
                pod,
                "--container=ate-api-server",
                f"--since-time={stamp(since)}",
            ]
        )
        records.extend(output.splitlines())
    return "\n".join(records) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actors", type=int, default=5)
    parser.add_argument("--actor-prefix", default="trial-agent")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--delay-ms", type=int, default=2000)
    parser.add_argument("--poll-ms", type=int, default=25)
    parser.add_argument(
        "--duplicate-notifications",
        action="store_true",
        help="send every completion notification twice to exercise idempotency",
    )
    parser.add_argument("--actor-port-base", type=int, default=8100)
    parser.add_argument("--broker-port", type=int, default=8181)
    parser.add_argument("--atespace", default="llm-d-agentic-poc")
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--kube-context", default="kind-llmd-agentic-poc")
    parser.add_argument(
        "--inference-description",
        default="deterministic delayed mock; no LLM and no GPU",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/five-actor"))
    args = parser.parse_args()

    actors = [f"{args.actor_prefix}-{number}" for number in range(1, args.actors + 1)]
    actor_urls = {
        actor: f"http://127.0.0.1:{args.actor_port_base + index}"
        for index, actor in enumerate(actors, start=1)
    }
    broker_url = f"http://127.0.0.1:{args.broker_port}"
    capture_started_at = now()
    trials = []

    with ExitStack() as stack:
        processes = []
        broker = stack.enter_context(
            BackgroundProcess(
                [
                    "kubectl",
                    "--context",
                    args.kube_context,
                    "-n",
                    args.atespace,
                    "port-forward",
                    "service/mock-broker",
                    f"{args.broker_port}:8080",
                ]
            )
        )
        processes.append(broker)
        for index, actor in enumerate(actors, start=1):
            proxy = stack.enter_context(
                BackgroundProcess(
                    [
                        args.ate_cli,
                        "--context",
                        args.kube_context,
                        "proxy",
                        "actor",
                        actor,
                        f"{args.actor_port_base + index}:8080",
                        "-a",
                        args.atespace,
                    ]
                )
            )
            processes.append(proxy)

        wait_ready(f"{broker_url}/readyz", processes)
        for actor in actors:
            wait_ready(f"{actor_urls[actor]}/readyz", processes)
        suspend_all(args.ate_cli, args.kube_context, args.atespace, actors)

        for repetition in range(1, args.repetitions + 1):
            arms = ["completion-wake", "always-on"]
            if repetition % 2 == 0:
                arms.reverse()
            for arm in arms:
                trial = run_trial(
                    arm,
                    repetition,
                    actors,
                    actor_urls,
                    broker_url,
                    args.delay_ms,
                    args.poll_ms,
                    args.ate_cli,
                    args.kube_context,
                    args.atespace,
                    args.duplicate_notifications,
                )
                trials.append(trial)
                print(
                    f"repetition={repetition} arm={arm} "
                    f"latency={trial['application_latency_seconds']:.3f}s",
                    flush=True,
                )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "method": {
            "paired_repetitions": args.repetitions,
            "order": "alternating",
            "running_definition": "running state until next committed non-running transition",
            "inference": args.inference_description,
            "notification_delivery": "experiment controller; not a durable notifier",
            "duplicate_notifications": args.duplicate_notifications,
        },
        "trials": trials,
    }
    manifest_path = args.output_dir / "trial-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    lifecycle_text = collect_lifecycle_logs(args.kube_context, capture_started_at)
    lifecycle_path = args.output_dir / "substrate-lifecycle.jsonl"
    lifecycle_path.write_text(lifecycle_text)
    result = analyze(load_events(lifecycle_text.splitlines()), manifest)
    (args.output_dir / "comparison.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n"
    )
    with (args.output_dir / "comparison.csv").open("w", newline="") as output:
        write_csv(result, output)

    invalid = [trial for trial in result["trials"] if not trial["valid"]]
    if invalid:
        raise RuntimeError(
            f"{len(invalid)} trial(s) failed telemetry completeness checks"
        )
    print(f"wrote results to {args.output_dir}")


if __name__ == "__main__":
    main()
