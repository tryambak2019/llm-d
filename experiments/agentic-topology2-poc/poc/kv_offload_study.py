"""Compare direct HBM replay with CPU-offload prefetch under KV pressure."""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .kv_offload_config import load_kv_offload_config
from .performance_study import make_prompt, stream_completion


def exact_session_prompt(tokens: int, repetition: int) -> str:
    return make_prompt(tokens, 1.0, f"stable-session-{repetition}")


class KvOffloadStudy:
    def __init__(self, arm: str, output_dir: Path, config: dict[str, Any]) -> None:
        self.arm = arm
        self.output_dir = output_dir
        self.config = config
        self.endpoint = os.environ["TOPOLOGY2_INFERENCE_URL"]
        self.headers = {
            "Modal-Key": os.environ["MODAL_KEY"],
            "Modal-Secret": os.environ["MODAL_SECRET"],
        }
        self.records_path = output_dir / "kv-request-results.jsonl"
        self.started = time.monotonic()

    def request(
        self, phase: str, prompt: str, max_tokens: int, request_id: str
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "schema_version": 1,
            "wall_time": datetime.now(UTC).isoformat(),
            "arm": self.arm,
            "phase": phase,
            "request_id": request_id,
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
        with self.records_path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(record, sort_keys=True) + "\n")
        if record["error_type"]:
            raise RuntimeError(f"{phase} request failed: {record['error_type']}")
        return record

    def apply_pressure(self, repetition: int) -> None:
        count = self.config["pressure_requests"]
        concurrency = self.config["pressure_concurrency"]
        for start in range(0, count, concurrency):
            slots = range(start, min(start + concurrency, count))
            with ThreadPoolExecutor(max_workers=concurrency) as executor:
                list(
                    executor.map(
                        lambda slot: self.request(
                            "pressure",
                            make_prompt(
                                self.config["pressure_context_tokens"],
                                0.0,
                                f"pressure-{repetition}-{slot}",
                            ),
                            1,
                            f"pressure-{repetition}-{slot}",
                        ),
                        slots,
                    )
                )

    def run(self) -> dict[str, Any]:
        repetitions = []
        for repetition in range(1, self.config["repetitions"] + 1):
            prompt = exact_session_prompt(
                self.config["session_context_tokens"], repetition
            )
            seed = self.request(
                "seed", prompt, self.config["seed_output_tokens"], f"seed-{repetition}"
            )
            self.apply_pressure(repetition)
            time.sleep(self.config["settle_seconds"])
            prefetch = None
            if self.arm == "cpu-offload-prefetch":
                prefetch = self.request(
                    "prefetch",
                    prompt,
                    self.config["prefetch_output_tokens"],
                    f"prefetch-{repetition}",
                )
            replay = self.request(
                "replay",
                prompt,
                self.config["replay_output_tokens"],
                f"replay-{repetition}",
            )
            repetitions.append(
                {
                    "repetition": repetition,
                    "seed_ttft_seconds": seed["ttft_seconds"],
                    "prefetch_latency_seconds": (
                        prefetch["latency_seconds"] if prefetch else None
                    ),
                    "replay_ttft_seconds": replay["ttft_seconds"],
                    "replay_latency_seconds": replay["latency_seconds"],
                    "resume_wall_seconds": replay["latency_seconds"]
                    + (prefetch["latency_seconds"] if prefetch else 0),
                }
            )
        evidence = {
            "schema_version": 1,
            "arm": self.arm,
            "model": self.config["model"],
            "gpu": self.config["gpu"],
            "completed_at": datetime.now(UTC).isoformat(),
            "elapsed_seconds": round(time.monotonic() - self.started, 6),
            "repetitions": repetitions,
            "credentials_recorded": False,
            "prompt_or_response_text_recorded": False,
        }
        (self.output_dir / "kv-arm-summary.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--arm", choices=["hbm-only", "cpu-offload-prefetch"], required=True
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    evidence = KvOffloadStudy(args.arm, args.output_dir, load_kv_offload_config()).run()
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
