"""Run paired Topology 2 trials through real Agent Substrate actors."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import URLError

from .events import emit
from .external_loop import ExternalLoop
from .httpjson import HTTPStatusError, request_json
from .lifecycle import load_events, parse_timestamp, summarize_trial
from .live_config import MODEL_REVISION


def now() -> datetime:
    return datetime.now(UTC)


def stamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def run_checked(command: list[str]) -> str:
    return subprocess.run(command, check=True, text=True, capture_output=True).stdout


def openai_inference(
    url: str,
    model: str,
    modal_key: str,
    modal_secret: str,
    max_tokens: int,
    temperature: float,
    timeout: float,
):
    """Build an external inference callable without exposing credentials to actors."""
    headers = {}
    if modal_key or modal_secret:
        if not modal_key or not modal_secret:
            raise ValueError("MODAL_KEY and MODAL_SECRET must be provided together")
        headers = {"Modal-Key": modal_key, "Modal-Secret": modal_secret}

    def infer(tenant: str, session: str, request: str, prompt: str) -> str:
        started = time.monotonic()
        emit(
            "modal_inference_requested",
            "external-loop",
            tenant_id=tenant,
            agent_session_id=session,
            inference_request_id=request,
            model=model,
            max_tokens=max_tokens,
            timeout_seconds=timeout,
        )
        try:
            status, response = request_json(
                "POST",
                url,
                {
                    "model": model,
                    "prompt": prompt,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "user": f"{tenant}:{session}:{request}",
                },
                timeout=timeout,
                headers=headers,
            )
        except Exception as error:
            emit(
                "modal_inference_failed",
                "external-loop",
                tenant_id=tenant,
                agent_session_id=session,
                inference_request_id=request,
                error_type=type(error).__name__,
                http_status=getattr(error, "status", None),
                latency_seconds=round(time.monotonic() - started, 6),
            )
            raise
        choices = response.get("choices") or []
        if not choices or not isinstance(choices[0].get("text"), str):
            raise RuntimeError("inference response has no text completion")
        emit(
            "modal_inference_completed",
            "external-loop",
            tenant_id=tenant,
            agent_session_id=session,
            inference_request_id=request,
            completion_id=response.get("id"),
            finish_reason=choices[0].get("finish_reason"),
            http_status=status,
            latency_seconds=round(time.monotonic() - started, 6),
            usage=response.get("usage"),
        )
        return choices[0]["text"]

    return infer


class BackgroundProcess:
    def __init__(self, command: list[str]):
        self.command = command
        self.process: subprocess.Popen[bytes] | None = None

    def __enter__(self):
        self.process = subprocess.Popen(
            self.command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        return self

    def __exit__(self, *_: object) -> None:
        assert self.process is not None
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def wait_ready(url: str, process: BackgroundProcess, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.process is not None and process.process.poll() is not None:
            raise RuntimeError(f"proxy exited: {' '.join(process.command)}")
        try:
            request_json("GET", url, timeout=1)
            return
        except (HTTPStatusError, URLError, TimeoutError, ConnectionError):
            time.sleep(0.25)
    raise TimeoutError(f"timed out waiting for {url}")


def actor_metadata(
    ate_cli: str, context: str, atespace: str, actor_name: str
) -> dict[str, str]:
    raw = run_checked(
        [
            ate_cli,
            "--context",
            context,
            "get",
            "actor",
            actor_name,
            "-a",
            atespace,
            "-o",
            "json",
        ]
    )
    record = json.loads(raw)
    metadata = record.get("metadata") or {}
    actor_uid = str(metadata.get("uid") or metadata.get("UID") or "")
    if not actor_uid:
        raise RuntimeError(f"actor {actor_name} has no metadata UID")
    return {"actor_name": actor_name, "actor_uid": actor_uid}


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
        records.extend(
            run_checked(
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
            ).splitlines()
        )
    return "\n".join(records) + "\n"


def run_trial(
    arm: str,
    repetition: int,
    loop: ExternalLoop,
    actors: list[str],
    actor_urls: dict[str, str],
    inference_delay_ms: int,
    ate_cli: str,
    context: str,
    atespace: str,
) -> dict[str, Any]:
    suspend_all(ate_cli, context, atespace, actors)
    started_at = now()

    if arm == "always-on":
        with ThreadPoolExecutor(max_workers=len(actors)) as executor:
            list(
                executor.map(
                    lambda actor: request_json(
                        "GET", f"{actor_urls[actor]}/readyz", timeout=30
                    ),
                    actors,
                )
            )
    elif arm != "wake-on-stateful-tool":
        raise ValueError(f"unknown arm: {arm}")

    def qa(actor: str) -> dict[str, Any]:
        time.sleep(inference_delay_ms / 1000)
        result = loop.run_qa(
            atespace,
            actor,
            f"Reply briefly to the bounded test question for {actor}.",
            f"r{repetition}-{arm}-{actor}-qa-{uuid.uuid4()}",
        )
        return {
            "actor": actor,
            "qa_turn_id": result["turn_id"],
            "history_entries": len(loop.read_history(atespace, actor)),
        }

    with ThreadPoolExecutor(max_workers=len(actors)) as executor:
        results = list(executor.map(qa, actors))
    qa_completed_at = now()

    def tools(actor: str) -> dict[str, Any]:
        token = f"r{repetition}-{arm}-{actor}-{uuid.uuid4()}"
        written = loop.execute_tool(
            atespace,
            actor,
            f"{token}-write",
            f"{token}-put",
            "state_put",
            {"key": "workspace", "value": token},
        )
        duplicate = loop.execute_tool(
            atespace,
            actor,
            f"{token}-write",
            f"{token}-put",
            "state_put",
            {"key": "workspace", "value": token},
        )
        if arm == "wake-on-stateful-tool":
            suspend_all(ate_cli, context, atespace, [actor])
        read = loop.execute_tool(
            atespace,
            actor,
            f"{token}-read",
            f"{token}-get",
            "state_get",
            {"key": "workspace"},
        )
        return {
            "actor": actor,
            "write_version": written["version"],
            "duplicate_replayed": duplicate["duplicate"],
            "read_matches": read.get("value") == token,
        }

    with ThreadPoolExecutor(max_workers=len(actors)) as executor:
        tool_results = list(executor.map(tools, actors))
    completed_at = now()
    suspend_all(ate_cli, context, atespace, actors)
    ended_at = now()

    for qa_result, tool_result in zip(results, tool_results):
        qa_result.update(tool_result)
    failures = []
    for result in results:
        if result["history_entries"] < 2:
            failures.append(f"{result['actor']}: external history incomplete")
        if not result["duplicate_replayed"]:
            failures.append(f"{result['actor']}: duplicate was not replayed")
        if not result["read_matches"]:
            failures.append(f"{result['actor']}: state did not persist")
    return {
        "repetition": repetition,
        "arm": arm,
        "actor_count": len(actors),
        "actors": actors,
        "inference_delay_ms": inference_delay_ms,
        "started_at": stamp(started_at),
        "qa_completed_at": stamp(qa_completed_at),
        "application_completed_at": stamp(completed_at),
        "ended_at": stamp(ended_at),
        "application_latency_seconds": round(
            (completed_at - started_at).total_seconds(), 6
        ),
        "results": results,
        "failures": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actors", type=int, default=5)
    parser.add_argument("--actor-prefix", default="topology2-agent")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--inference-delay-ms", type=int, default=2000)
    parser.add_argument("--inference-url")
    parser.add_argument("--inference-model", default="Qwen/Qwen3-1.7B")
    parser.add_argument("--inference-max-tokens", type=int, default=32)
    parser.add_argument("--inference-temperature", type=float, default=0)
    parser.add_argument("--inference-timeout", type=float, default=180)
    parser.add_argument("--actor-port-base", type=int, default=8300)
    parser.add_argument("--atespace", default="llm-d-agentic-topology2")
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--kube-context", default="kind-llmd-agentic-poc")
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/substrate-gate")
    )
    args = parser.parse_args()
    if (
        args.actors < 1
        or args.repetitions < 1
        or args.inference_delay_ms < 0
        or args.inference_max_tokens < 1
        or args.inference_timeout <= 0
    ):
        parser.error("counts/timeouts must be positive and delay non-negative")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    inference = (
        openai_inference(
            args.inference_url,
            args.inference_model,
            os.environ.get("MODAL_KEY", ""),
            os.environ.get("MODAL_SECRET", ""),
            args.inference_max_tokens,
            args.inference_temperature,
            args.inference_timeout,
        )
        if args.inference_url
        else lambda tenant, session, request, prompt: (
            f"deterministic:{tenant}:{session}:{request}:{prompt}"
        )
    )

    actors = [f"{args.actor_prefix}-{number}" for number in range(1, args.actors + 1)]
    metadata = {
        actor: actor_metadata(args.ate_cli, args.kube_context, args.atespace, actor)
        for actor in actors
    }
    actor_urls = {
        actor: f"http://127.0.0.1:{args.actor_port_base + index}"
        for index, actor in enumerate(actors, start=1)
    }
    capture_started_at = now()
    trials = []

    with ExitStack() as stack:
        processes: dict[str, BackgroundProcess] = {}
        for index, actor in enumerate(actors, start=1):
            process = stack.enter_context(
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
            processes[actor] = process

        loop = ExternalLoop(
            str(args.output_dir / "external-loop.sqlite"),
            inference=inference,
        )
        try:
            for actor in actors:
                wait_ready(f"{actor_urls[actor]}/readyz", processes[actor])
                loop.register_session(
                    args.atespace,
                    actor,
                    actor,
                    metadata[actor]["actor_uid"],
                    1,
                    actor_urls[actor],
                )
            suspend_all(args.ate_cli, args.kube_context, args.atespace, actors)

            for repetition in range(1, args.repetitions + 1):
                arms = ["wake-on-stateful-tool", "always-on"]
                if repetition % 2 == 0:
                    arms.reverse()
                for arm in arms:
                    trials.append(
                        run_trial(
                            arm,
                            repetition,
                            loop,
                            actors,
                            actor_urls,
                            args.inference_delay_ms,
                            args.ate_cli,
                            args.kube_context,
                            args.atespace,
                        )
                    )
        finally:
            loop.close()

    lifecycle_text = collect_lifecycle_logs(args.kube_context, capture_started_at)
    (args.output_dir / "substrate-lifecycle.jsonl").write_text(lifecycle_text)
    events = load_events(lifecycle_text.splitlines())
    analyzed = []
    for trial in trials:
        summary = summarize_trial(
            events,
            set(trial["actors"]),
            parse_timestamp(trial["started_at"]),
            parse_timestamp(trial["qa_completed_at"]),
            parse_timestamp(trial["ended_at"]),
        )
        combined = trial | summary
        if (
            trial["arm"] == "wake-on-stateful-tool"
            and summary["no_wake_window_transition_count"]
        ):
            combined["errors"] = [
                *combined["errors"],
                "actor lifecycle transition occurred during inference/history-only window",
            ]
            combined["valid"] = False
        if trial["failures"]:
            combined["errors"] = [*combined["errors"], *trial["failures"]]
            combined["valid"] = False
        analyzed.append(combined)

    evidence = {
        "schema_version": 1,
        "scope": (
            "real Agent Substrate lifecycle with external live llm-d inference"
            if args.inference_url
            else "real Agent Substrate lifecycle with deterministic external inference; no LLM or GPU"
        ),
        "inference": {
            "mode": "live-llm-d" if args.inference_url else "deterministic",
            "model": args.inference_model if args.inference_url else None,
            "model_revision": MODEL_REVISION if args.inference_url else None,
            "max_tokens": args.inference_max_tokens if args.inference_url else None,
            "temperature": (args.inference_temperature if args.inference_url else None),
            "timeout_seconds": args.inference_timeout if args.inference_url else None,
        },
        "actors": metadata,
        "trials": analyzed,
    }
    (args.output_dir / "comparison.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    )
    if invalid := [trial for trial in analyzed if not trial["valid"]]:
        raise RuntimeError(f"{len(invalid)} trial(s) failed: {invalid}")
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
