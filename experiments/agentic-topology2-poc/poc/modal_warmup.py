"""Issue one recorded request so neither comparison arm owns Modal cold start."""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from .httpjson import request_json
from .live_config import CONTRACT, public_config, validate_config


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    endpoint = os.environ.get("TOPOLOGY2_INFERENCE_URL", "")
    config = public_config(endpoint)
    if errors := validate_config(config, require_live=True):
        raise RuntimeError(f"live preflight failed: {errors}")

    started = time.monotonic()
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
        headers={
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
