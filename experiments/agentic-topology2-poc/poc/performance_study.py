"""Run the opt-in KV, GPU, concurrency, and sessions-per-chip study."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from .performance_config import load_performance_config


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def make_prompt(target_tokens: int, shared_ratio: float, request_id: str) -> str:
    """Create a deterministic approximate-token prompt with controlled reuse."""
    words = [
        "apple",
        "banana",
        "cedar",
        "delta",
        "ember",
        "forest",
        "garden",
        "harbor",
        "island",
        "jasmine",
        "kernel",
        "lemon",
        "meadow",
        "north",
        "ocean",
        "paper",
        "quartz",
        "river",
        "stone",
        "timber",
        "umber",
        "valley",
        "willow",
        "xenon",
        "yellow",
        "zebra",
        "amber",
        "breeze",
        "cloud",
        "dream",
    ]
    digest = hashlib.sha256(request_id.encode()).digest()
    unique_word = words[digest[0] % len(words)]
    shared = max(0, min(target_tokens, round(target_tokens * shared_ratio)))
    unique = target_tokens - shared
    return " shared" * shared + f" request-{request_id}" + (f" {unique_word}" * unique)


def stream_completion(
    endpoint: str,
    headers: dict[str, str],
    model: str,
    prompt: str,
    max_tokens: int,
    timeout: float,
    request_id: str,
) -> dict[str, Any]:
    started = time.monotonic()
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "max_tokens": max_tokens,
            "temperature": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "user": request_id,
        }
    ).encode()
    request = Request(endpoint, data=body, method="POST")
    request.add_header("Accept", "text/event-stream")
    request.add_header("Content-Type", "application/json")
    for name, value in headers.items():
        request.add_header(name, value)

    first_token_at: float | None = None
    completion_id: str | None = None
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    with urlopen(request, timeout=timeout) as response:
        status = response.status
        for raw_line in response:
            line = raw_line.decode(errors="replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line.removeprefix("data:").strip()
            if payload == "[DONE]":
                break
            message = json.loads(payload)
            completion_id = completion_id or message.get("id")
            usage = message.get("usage") or usage
            choices = message.get("choices") or []
            if choices:
                choice = choices[0]
                if first_token_at is None and choice.get("text"):
                    first_token_at = time.monotonic()
                finish_reason = choice.get("finish_reason") or finish_reason
    ended = time.monotonic()
    if status != 200:
        raise RuntimeError(f"unexpected completion status {status}")
    if not completion_id or not finish_reason:
        raise RuntimeError("streaming completion omitted identity or finish reason")
    if not isinstance(usage, dict) or not all(
        isinstance(usage.get(name), int)
        for name in ("prompt_tokens", "completion_tokens", "total_tokens")
    ):
        raise RuntimeError("streaming completion omitted integer usage counters")
    return {
        "http_status": status,
        "completion_id": completion_id,
        "finish_reason": finish_reason,
        "ttft_seconds": (
            round(first_token_at - started, 6) if first_token_at is not None else None
        ),
        "latency_seconds": round(ended - started, 6),
        "usage": usage,
    }


class Study:
    def __init__(self, output_dir: Path, config: dict[str, Any]) -> None:
        self.output_dir = output_dir
        self.config = config
        self.endpoint = os.environ["TOPOLOGY2_INFERENCE_URL"]
        self.headers = {
            "Modal-Key": os.environ["MODAL_KEY"],
            "Modal-Secret": os.environ["MODAL_SECRET"],
        }
        self.results_path = output_dir / "request-results.jsonl"
        self.started = time.monotonic()
        # Reserve five minutes of the declared GPU budget for cold start/cleanup.
        self.study_seconds = config["cost"]["maximum_gpu_seconds"] - 300
        self.records: list[dict[str, Any]] = []
        self._write_lock = threading.Lock()

    def check_budget(self) -> None:
        if time.monotonic() - self.started >= self.study_seconds:
            raise TimeoutError("performance study reached its predeclared time budget")

    def one_request(
        self,
        phase: str,
        context_tokens: int,
        max_tokens: int,
        shared_ratio: float,
        concurrency: int,
        wave: int,
        slot: int,
        scheduled_epoch: float | None = None,
    ) -> dict[str, Any]:
        self.check_budget()
        request_id = f"{phase}-{wave}-{slot}-{uuid.uuid4()}"
        started_epoch = time.time()
        record: dict[str, Any] = {
            "schema_version": 1,
            "wall_time": datetime.now(UTC).isoformat(),
            "started_epoch": started_epoch,
            "phase": phase,
            "request_id": request_id,
            "context_token_target": context_tokens,
            "max_output_tokens": max_tokens,
            "shared_prefix_ratio": shared_ratio,
            "concurrency": concurrency,
            "wave": wave,
            "slot": slot,
            "scheduled_epoch": scheduled_epoch,
            "schedule_lag_seconds": (
                round(max(0.0, started_epoch - scheduled_epoch), 6)
                if scheduled_epoch is not None
                else None
            ),
        }
        try:
            record |= stream_completion(
                self.endpoint,
                self.headers,
                self.config["model"],
                make_prompt(context_tokens, shared_ratio, request_id),
                max_tokens,
                self.config["request_timeout_seconds"],
                request_id,
            )
            record["error_type"] = None
        except (OSError, TimeoutError, json.JSONDecodeError, RuntimeError) as error:
            record |= {
                "http_status": getattr(error, "code", None),
                "completion_id": None,
                "finish_reason": None,
                "ttft_seconds": None,
                "latency_seconds": None,
                "usage": None,
                "error_type": type(error).__name__,
            }
        record["completed_epoch"] = time.time()
        record["scheduled_end_to_end_seconds"] = (
            round(record["completed_epoch"] - scheduled_epoch, 6)
            if scheduled_epoch is not None
            else None
        )
        with self._write_lock:
            with self.results_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps(record, sort_keys=True) + "\n")
            self.records.append(record)
        return record

    def wave(
        self,
        phase: str,
        context_tokens: int,
        max_tokens: int,
        shared_ratio: float,
        concurrency: int,
        wave: int,
    ) -> list[dict[str, Any]]:
        barrier = threading.Barrier(concurrency)

        def invoke(slot: int) -> dict[str, Any]:
            barrier.wait(timeout=30)
            return self.one_request(
                phase,
                context_tokens,
                max_tokens,
                shared_ratio,
                concurrency,
                wave,
                slot,
            )

        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            return list(executor.map(invoke, range(1, concurrency + 1)))

    def discovery(self) -> None:
        discovery = self.config["discovery"]
        for concurrency in discovery["concurrency"]:
            self.wave(
                "metrics-discovery",
                discovery["context_token_target"],
                discovery["max_output_tokens"],
                0.5,
                concurrency,
                1,
            )
        if any(record["error_type"] for record in self.records):
            raise RuntimeError("metrics discovery request failed")
        if any(record["ttft_seconds"] is None for record in self.records):
            raise RuntimeError("metrics discovery did not observe streaming TTFT")

    def kv_cache(self) -> None:
        kv = self.config["kv_cache"]
        for ratio in kv["shared_prefix_ratios"]:
            for repetition in range(1, kv["repetitions"] + 1):
                self.wave(
                    f"kv-reuse-{int(ratio * 100)}",
                    kv["context_token_target"],
                    kv["max_output_tokens"],
                    ratio,
                    1,
                    repetition,
                )
        self.wave(
            "kv-pressure",
            kv["context_token_target"],
            kv["max_output_tokens"],
            0.0,
            kv["pressure_concurrency"],
            1,
        )
        for ratio in kv["shared_prefix_ratios"]:
            self.wave(
                f"kv-after-pressure-{int(ratio * 100)}",
                kv["context_token_target"],
                kv["max_output_tokens"],
                ratio,
                1,
                1,
            )

    def capacity(self) -> list[dict[str, Any]]:
        capacity = self.config["capacity"]
        decisions = []
        for context in capacity["context_token_targets"]:
            baseline = []
            for index in range(1, capacity["baseline_requests"] + 1):
                baseline.extend(
                    self.wave(
                        "capacity-baseline",
                        context,
                        capacity["max_output_tokens"],
                        0.0,
                        1,
                        index,
                    )
                )
            baseline_p95 = percentile(
                [
                    record["ttft_seconds"]
                    for record in baseline
                    if record["ttft_seconds"] is not None
                ],
                0.95,
            )
            for concurrency in capacity["concurrency"]:
                records = []
                for wave in range(1, capacity["waves"] + 1):
                    records.extend(
                        self.wave(
                            "capacity-ramp",
                            context,
                            capacity["max_output_tokens"],
                            0.0,
                            concurrency,
                            wave,
                        )
                    )
                errors = sum(record["error_type"] is not None for record in records)
                error_rate = errors / len(records)
                p95 = percentile(
                    [
                        record["ttft_seconds"]
                        for record in records
                        if record["ttft_seconds"] is not None
                    ],
                    0.95,
                )
                stop_reasons = []
                if error_rate >= capacity["error_rate_stop"]:
                    stop_reasons.append("error-rate")
                if (
                    baseline_p95 is not None
                    and p95 is not None
                    and p95 > baseline_p95 * capacity["p95_ttft_multiplier_stop"]
                ):
                    stop_reasons.append("ttft-slo")
                decision = {
                    "context_token_target": context,
                    "concurrency": concurrency,
                    "sample_count": len(records),
                    "error_rate": error_rate,
                    "baseline_p95_ttft_seconds": baseline_p95,
                    "p95_ttft_seconds": p95,
                    "stop_reasons": stop_reasons,
                }
                decisions.append(decision)
                if stop_reasons:
                    break
        return decisions


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    phases: dict[str, dict[str, Any]] = {}
    for phase in sorted({record["phase"] for record in records}):
        selected = [record for record in records if record["phase"] == phase]
        latencies = [
            record["latency_seconds"]
            for record in selected
            if record["latency_seconds"] is not None
        ]
        ttfts = [
            record["ttft_seconds"]
            for record in selected
            if record["ttft_seconds"] is not None
        ]
        phases[phase] = {
            "requests": len(selected),
            "errors": sum(record["error_type"] is not None for record in selected),
            "latency_p50_seconds": percentile(latencies, 0.5),
            "latency_p95_seconds": percentile(latencies, 0.95),
            "ttft_p50_seconds": percentile(ttfts, 0.5),
            "ttft_p95_seconds": percentile(ttfts, 0.95),
        }
    return phases


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--phase", choices=["discovery", "full"], required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    config = load_performance_config()
    study = Study(args.output_dir, config)
    capacity_decisions: list[dict[str, Any]] = []
    study.discovery()
    if args.phase == "full":
        study.kv_cache()
        capacity_decisions = study.capacity()
    evidence = {
        "schema_version": 1,
        "phase": args.phase,
        "model": config["model"],
        "gpu": config["gpu"],
        "completed_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - study.started, 6),
        "phases": summarize(study.records),
        "capacity_decisions": capacity_decisions,
        "credentials_recorded": False,
        "response_text_recorded": False,
    }
    (args.output_dir / f"performance-{args.phase}.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
