"""Run a randomized mixed-session comparison of three prefetch policies."""

from __future__ import annotations

import argparse
import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .kv_screening_config import POLICIES, load_kv_screening_config
from .performance_study import make_prompt, stream_completion


def balanced_policy_order(count: int, seed: int) -> list[str]:
    if count % len(POLICIES):
        raise ValueError("count must be divisible by the policy count")
    policies = POLICIES * (count // len(POLICIES))
    random.Random(seed).shuffle(policies)
    return policies


def session_prompt(tokens: int, bucket_seconds: int, index: int) -> str:
    # The session identifier occurs before the repeated body, so distinct
    # sessions diverge near the start instead of sharing one synthetic prefix.
    # The same returned string is retained for byte-identical replay.
    return make_prompt(tokens, 0.0, f"screen-{bucket_seconds}-{index}")


class KvScreeningStudy:
    def __init__(self, output_dir: Path, config: dict[str, Any]) -> None:
        self.output_dir = output_dir
        self.config = config
        self.endpoint = os.environ["TOPOLOGY2_INFERENCE_URL"]
        self.headers = {
            "Modal-Key": os.environ["MODAL_KEY"],
            "Modal-Secret": os.environ["MODAL_SECRET"],
        }
        self.records_path = output_dir / "screening-request-results.jsonl"
        self.started = time.monotonic()
        self.started_epoch = time.time()
        self._write_lock = threading.Lock()
        self._resumption_slots = threading.Semaphore(
            config["maximum_in_flight_resumptions"]
        )

    def check_budget(self) -> None:
        # Reserve 30 seconds for evidence extraction and app cleanup.
        if (
            time.monotonic() - self.started
            >= self.config["cost"]["maximum_gpu_seconds"] - 30
        ):
            raise TimeoutError("KV screening reached its predeclared GPU-time budget")

    def request(
        self,
        *,
        phase: str,
        prompt: str,
        max_tokens: int,
        request_id: str,
        policy: str | None = None,
        idle_bucket_seconds: int | None = None,
        scheduled_epoch: float | None = None,
    ) -> dict[str, Any]:
        self.check_budget()
        started_epoch = time.time()
        record: dict[str, Any] = {
            "schema_version": 1,
            "wall_time": datetime.now(UTC).isoformat(),
            "phase": phase,
            "request_id": request_id,
            "policy": policy,
            "idle_bucket_seconds": idle_bucket_seconds,
            "scheduled_epoch": scheduled_epoch,
            "started_epoch": started_epoch,
            "schedule_lag_seconds": (
                max(0.0, started_epoch - scheduled_epoch)
                if scheduled_epoch is not None
                else None
            ),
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
        except (OSError, TimeoutError, json.JSONDecodeError) as error:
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
                        lambda item: self.request(
                            phase=phase,
                            prompt=item[1],
                            max_tokens=max_tokens,
                            request_id=item[0],
                        ),
                        selected,
                    )
                )
        return records

    def seed_bucket(
        self, bucket_seconds: int
    ) -> tuple[list[dict[str, Any]], list[str]]:
        count = self.config["sessions_per_idle_bucket"]
        prompts = [
            session_prompt(self.config["session_context_tokens"], bucket_seconds, index)
            for index in range(1, count + 1)
        ]
        items = [
            (f"seed-{bucket_seconds}-{index}", prompt)
            for index, prompt in enumerate(prompts, 1)
        ]
        records = self.wave(
            "seed",
            items,
            self.config["seed_concurrency"],
            self.config["seed_output_tokens"],
        )
        return records, prompts

    def pressure(self, bucket_seconds: int) -> None:
        items = [
            (
                f"pressure-{bucket_seconds}-{index}",
                make_prompt(
                    self.config["pressure_context_tokens"],
                    0.0,
                    f"screen-pressure-{bucket_seconds}-{index}",
                ),
            )
            for index in range(1, self.config["pressure_requests"] + 1)
        ]
        self.wave("pressure", items, self.config["pressure_concurrency"])

    @staticmethod
    def wait_until(epoch: float) -> None:
        remaining = epoch - time.time()
        if remaining > 0:
            time.sleep(remaining)

    def resume_one(
        self,
        *,
        bucket_seconds: int,
        index: int,
        policy: str,
        prompt: str,
        seed_completed_epoch: float,
        scheduled_epoch: float,
    ) -> dict[str, Any]:
        prefetch = None
        prefetch_started_epoch = None
        if policy == "overlapped-prefetch":
            prefetch_scheduled = scheduled_epoch - self.config["overlap_lead_seconds"]
            self.wait_until(prefetch_scheduled)
            prefetch_started_epoch = time.time()
            prefetch = self.request(
                phase="prefetch",
                prompt=prompt,
                max_tokens=self.config["prefetch_output_tokens"],
                request_id=f"prefetch-{bucket_seconds}-{index}",
                policy=policy,
                idle_bucket_seconds=bucket_seconds,
                scheduled_epoch=prefetch_scheduled,
            )
        self.wait_until(scheduled_epoch)
        with self._resumption_slots:
            if policy == "synchronous-prefetch":
                prefetch_started_epoch = time.time()
                prefetch = self.request(
                    phase="prefetch",
                    prompt=prompt,
                    max_tokens=self.config["prefetch_output_tokens"],
                    request_id=f"prefetch-{bucket_seconds}-{index}",
                    policy=policy,
                    idle_bucket_seconds=bucket_seconds,
                    scheduled_epoch=scheduled_epoch,
                )
            replay = self.request(
                phase="replay",
                prompt=prompt,
                max_tokens=self.config["replay_output_tokens"],
                request_id=f"replay-{bucket_seconds}-{index}",
                policy=policy,
                idle_bucket_seconds=bucket_seconds,
                scheduled_epoch=scheduled_epoch,
            )
        completed_epoch = replay["completed_epoch"]
        return {
            "session_index": index,
            "policy": policy,
            "idle_bucket_seconds": bucket_seconds,
            "actual_idle_seconds": scheduled_epoch - seed_completed_epoch,
            "scheduled_epoch": scheduled_epoch,
            "replay_schedule_lag_seconds": replay["schedule_lag_seconds"],
            "prefetch_latency_seconds": (
                prefetch["latency_seconds"] if prefetch else None
            ),
            "replay_ttft_seconds": replay["ttft_seconds"],
            "replay_latency_seconds": replay["latency_seconds"],
            "user_visible_resume_seconds": completed_epoch - scheduled_epoch,
            "prefetch_to_completion_seconds": (
                completed_epoch - prefetch_started_epoch
                if prefetch_started_epoch is not None
                else None
            ),
            "error_type": None,
        }

    def run_bucket(self, bucket_seconds: int) -> list[dict[str, Any]]:
        seeds, prompts = self.seed_bucket(bucket_seconds)
        self.pressure(bucket_seconds)
        policies = balanced_policy_order(
            len(prompts), self.config["random_seed"] + bucket_seconds
        )
        earliest = max(
            time.time() + 1,
            max(record["completed_epoch"] for record in seeds) + bucket_seconds,
        )
        interval = 1 / self.config["offered_resumptions_per_second"]
        cases = [
            {
                "bucket_seconds": bucket_seconds,
                "index": index,
                "policy": policies[index - 1],
                "prompt": prompts[index - 1],
                "seed_completed_epoch": seeds[index - 1]["completed_epoch"],
                "scheduled_epoch": earliest + (index - 1) * interval,
            }
            for index in range(1, len(prompts) + 1)
        ]
        # At 0.3 rps and a cap of two, eight scheduling threads provide ample
        # headroom without changing server-side admission control.
        with ThreadPoolExecutor(max_workers=8) as executor:
            return list(executor.map(lambda case: self.resume_one(**case), cases))

    def run(self) -> dict[str, Any]:
        resumptions = []
        for bucket_seconds in self.config["idle_bucket_seconds"]:
            resumptions.extend(self.run_bucket(bucket_seconds))
        evidence = {
            "schema_version": 1,
            "model": self.config["model"],
            "gpu": self.config["gpu"],
            "completed_at": datetime.now(UTC).isoformat(),
            "elapsed_seconds": time.monotonic() - self.started,
            "resumptions": resumptions,
            "credentials_recorded": False,
            "prompt_or_response_text_recorded": False,
        }
        (self.output_dir / "kv-screening-study.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    evidence = KvScreeningStudy(args.output_dir, load_kv_screening_config()).run()
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
