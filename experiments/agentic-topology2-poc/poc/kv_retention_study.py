"""Run one independently initialized point of the CPU-tier retention sweep."""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .kv_retention_config import POINTS, load_kv_retention_config
from .performance_study import stream_completion


def unique_prefix_prompt(tokens: int, identifier: str) -> str:
    # " shared" is one token for the pinned Qwen tokenizer. Put identity at
    # the front so sessions diverge in their first KV block, then reserve a
    # small allowance for the tokenized identifier.
    return f"request-{identifier}" + " shared" * max(1, tokens - 8)


def retention_prompt(tokens: int, session_count: int, index: int) -> str:
    return unique_prefix_prompt(tokens, f"retention-{session_count}-{index}")


class KvRetentionStudy:
    def __init__(
        self,
        output_dir: Path,
        config: dict[str, Any],
        session_count: int,
        replay_order: list[int] | None = None,
        lifecycle_index: int | None = None,
    ) -> None:
        allowed_counts = config.get(
            "session_count_points", [config.get("session_count")]
        )
        if session_count not in allowed_counts:
            raise ValueError(f"session count must be one of {allowed_counts or POINTS}")
        self.output_dir = output_dir
        self.config = config
        self.session_count = session_count
        self.replay_order = replay_order or list(range(1, session_count + 1))
        if sorted(self.replay_order) != list(range(1, session_count + 1)):
            raise ValueError(
                "replay order must contain every seeded session exactly once"
            )
        self.lifecycle_index = lifecycle_index
        self.endpoint = os.environ["TOPOLOGY2_INFERENCE_URL"]
        self.headers = {
            "Modal-Key": os.environ["MODAL_KEY"],
            "Modal-Secret": os.environ["MODAL_SECRET"],
        }
        self.records_path = output_dir / "retention-request-results.jsonl"
        self.started = time.monotonic()
        self._write_lock = threading.Lock()

    def check_budget(self) -> None:
        if (
            time.monotonic() - self.started
            >= self.config["cost"]["maximum_gpu_seconds_per_lifecycle"] - 30
        ):
            raise TimeoutError("KV retention point reached its GPU-time budget")

    def request(
        self, phase: str, prompt: str, max_tokens: int, request_id: str
    ) -> dict[str, Any]:
        self.check_budget()
        record: dict[str, Any] = {
            "schema_version": 1,
            "wall_time": datetime.now(UTC).isoformat(),
            "phase": phase,
            "request_id": request_id,
            "session_count": self.session_count,
            "started_epoch": time.time(),
        }
        try:
            record |= stream_completion(
                self.endpoint,
                self.headers,
                self.config["model"],
                prompt,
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
        with (
            self._write_lock,
            self.records_path.open("a", encoding="utf-8") as output,
        ):
            output.write(json.dumps(record, sort_keys=True) + "\n")
        if record["error_type"]:
            raise RuntimeError(f"{phase} request failed: {record['error_type']}")
        return record

    def wave(
        self,
        phase: str,
        prompts: list[tuple[str, str]],
        concurrency: int,
        max_tokens: int = 1,
    ) -> list[dict[str, Any]]:
        records = []
        for start in range(0, len(prompts), concurrency):
            selected = prompts[start : start + concurrency]
            with ThreadPoolExecutor(max_workers=concurrency) as executor:
                records.extend(
                    executor.map(
                        lambda item: self.request(phase, item[1], max_tokens, item[0]),
                        selected,
                    )
                )
        return records

    def assert_prompt_target(self, rows: list[dict[str, Any]], phase: str) -> None:
        tolerance = self.config["maximum_prompt_token_error_fraction"]
        target = self.config["session_context_tokens"]
        minimum = target * (1 - tolerance)
        maximum = target * (1 + tolerance)
        observed = [row["usage"]["prompt_tokens"] for row in rows]
        if not all(minimum <= tokens <= maximum for tokens in observed):
            raise RuntimeError(f"{phase} prompt tokens outside 8K contract: {observed}")

    def run(self) -> dict[str, Any]:
        time.sleep(self.config["settle_seconds"])
        baseline_epoch = time.time()
        prompts = [
            retention_prompt(
                self.config["session_context_tokens"], self.session_count, index
            )
            for index in range(1, self.session_count + 1)
        ]
        seeds = self.wave(
            "seed",
            [
                (f"seed-{self.session_count}-{index}", prompt)
                for index, prompt in enumerate(prompts, 1)
            ],
            self.config["seed_concurrency"],
            self.config["seed_output_tokens"],
        )
        self.assert_prompt_target(seeds, "seed")
        pressure = self.wave(
            "pressure",
            [
                (
                    f"pressure-{self.session_count}-{index}",
                    unique_prefix_prompt(
                        self.config["pressure_context_tokens"],
                        f"retention-pressure-{self.session_count}-{index}",
                    ),
                )
                for index in range(1, self.config["pressure_requests"] + 1)
            ],
            self.config["pressure_concurrency"],
            self.config.get("pressure_output_tokens", 1),
        )
        self.assert_prompt_target(pressure, "pressure")
        time.sleep(self.config["settle_seconds"])

        control = self.request(
            "unseeded-control",
            unique_prefix_prompt(
                self.config["session_context_tokens"],
                f"retention-unseeded-control-{self.session_count}",
            ),
            self.config["control_output_tokens"],
            f"unseeded-control-{self.session_count}",
        )
        self.assert_prompt_target([control], "negative control")
        time.sleep(self.config["settle_seconds"])
        pre_replay_epoch = time.time()

        replays = []
        for index in self.replay_order:
            prompt = prompts[index - 1]
            replays.append(
                self.request(
                    "replay",
                    prompt,
                    self.config["replay_output_tokens"],
                    f"replay-{self.session_count}-{index}",
                )
            )
            time.sleep(self.config["settle_seconds"])
        self.assert_prompt_target(replays, "replay")

        evidence = {
            "schema_version": 1,
            "model": self.config["model"],
            "gpu": self.config["gpu"],
            "session_count": self.session_count,
            "lifecycle_index": self.lifecycle_index,
            "replay_order": self.replay_order,
            "baseline_epoch": baseline_epoch,
            "pre_replay_epoch": pre_replay_epoch,
            "completed_at": datetime.now(UTC).isoformat(),
            "elapsed_seconds": round(time.monotonic() - self.started, 6),
            "seed_requests": len(seeds),
            "seed_prompt_tokens": [row["usage"]["prompt_tokens"] for row in seeds],
            "pressure_requests": len(pressure),
            "pressure_prompt_tokens": [
                row["usage"]["prompt_tokens"] for row in pressure
            ],
            "control": control,
            "replays": replays,
            "credentials_recorded": False,
            "prompt_or_response_text_recorded": False,
        }
        (self.output_dir / "kv-retention-study.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--session-count", type=int, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    evidence = KvRetentionStudy(
        args.output_dir, load_kv_retention_config(), args.session_count
    ).run()
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
