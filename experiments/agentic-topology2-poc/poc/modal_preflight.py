"""Write a redacted, machine-readable Modal trial configuration attestation."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .live_config import public_config, validate_config


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-live", action="store_true")
    args = parser.parse_args()
    endpoint = os.environ.get("TOPOLOGY2_INFERENCE_URL", "")
    config = public_config(endpoint)
    config["preflight"] = {
        "mode": "live" if args.require_live else "static",
        "endpoint_configured": bool(endpoint),
        "modal_key_configured": bool(os.environ.get("MODAL_KEY")),
        "modal_secret_configured": bool(os.environ.get("MODAL_SECRET")),
        "status": "pending",
    }
    errors = validate_config(config, require_live=args.require_live)
    config["preflight"]["status"] = "passed" if not errors else "failed"
    config["preflight"]["errors"] = errors
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n")
    print(json.dumps(config, indent=2, sort_keys=True))
    if errors:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
