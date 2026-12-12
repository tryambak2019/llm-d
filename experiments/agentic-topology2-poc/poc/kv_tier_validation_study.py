"""Run one lifecycle of the 24 GiB, four-session retention validation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .kv_retention_study import KvRetentionStudy
from .kv_tier_validation_config import load_kv_tier_validation_config


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--lifecycle-index", type=int, choices=(1, 2), required=True)
    args = parser.parse_args()
    config = load_kv_tier_validation_config()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    evidence = KvRetentionStudy(
        args.output_dir,
        config,
        config["session_count"],
        replay_order=config["replay_orders"][args.lifecycle_index - 1],
        lifecycle_index=args.lifecycle_index,
    ).run()
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
