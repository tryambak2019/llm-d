"""Issue one recorded request so neither comparison arm owns Modal cold start."""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from .httpjson import HTTPStatusError, request_json
from .live_config import CONTRACT, public_config, validate_config

AUTHORIZATION_ATTEMPTS = 16
AUTHORIZATION_RETRY_SECONDS = 1.0


def warmup_request(endpoint: str, headers: dict[str, str]) -> tuple[int, dict, int]:
    for attempt in range(1, AUTHORIZATION_ATTEMPTS + 1):
        try:
            status, response = request_json(
                "POST",
                endpoint,
                {
                    "model": CONTRACT["model"],
                    "prompt": "Reply with only: READY",
                    "max_tokens": CONTRACT["max_tokens"],
                    "temperature": CONTRACT["temperature"],
                },
                timeout=CONTRACT["inference_timeout_seconds"],
                headers=headers,
            )
            return status, response, attempt
        except HTTPStatusError as error:
            if error.status != 401 or attempt == AUTHORIZATION_ATTEMPTS:
                raise
            time.sleep(AUTHORIZATION_RETRY_SECONDS)
    raise AssertionError("authorization retry loop exhausted")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    endpoint = os.environ.get("TOPOLOGY2_INFERENCE_URL", "")
    config = public_config(endpoint)
    if errors := validate_config(config, require_live=True):
        raise RuntimeError(f"live preflight failed: {errors}")

    started = time.monotonic()
    status, response, authorization_attempts = warmup_request(
        endpoint,
        {
            "Modal-Key": os.environ["MODAL_KEY"],
            "Modal-Secret": os.environ["MODAL_SECRET"],
        },
    )
    choices = response.get("choices") or []
    if status != 200 or not choices:
        raise RuntimeError("Modal warm-up did not return a completion")
    evidence = {
        "schema_version": 1,
        "event": "modal_warmup_completed",
        "completed_at": datetime.now(UTC).isoformat(),
        "http_status": status,
        "latency_seconds": round(time.monotonic() - started, 6),
        "authorization_attempts": authorization_attempts,
        "completion_id": response.get("id"),
        "finish_reason": choices[0].get("finish_reason"),
        "usage": response.get("usage"),
        "model": CONTRACT["model"],
        "model_revision": CONTRACT["model_revision"],
        "response_text_recorded": False,
        "credentials_recorded": False,
    }
    args.output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
