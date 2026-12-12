"""Run one live arm with an in-memory, main-scoped disposable proxy token."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import subprocess
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--arm",
        choices=[
            "hbm-only",
            "cpu-offload-prefetch",
            "cpu-offload-screening",
            "cpu-offload-retention",
            "cpu-offload-tier-validation",
        ],
        required=True,
    )
    parser.add_argument("--session-count", type=int)
    parser.add_argument("--lifecycle-index", type=int, choices=(1, 2))
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.arm == "cpu-offload-retention" and args.session_count is None:
        parser.error("--session-count is required for the retention arm")
    if args.arm == "cpu-offload-tier-validation" and args.lifecycle_index is None:
        parser.error("--lifecycle-index is required for the tier validation arm")

    import modal

    config = json.loads(
        (Path(__file__).parents[1] / "kv-tier-validation-config.json").read_text()
    )
    if args.arm == "cpu-offload-tier-validation" and (
        importlib.metadata.version("modal") != config["modal_client_version"]
    ):
        raise RuntimeError("Modal client version does not match the frozen contract")

    workspace = modal.Workspace.from_context()
    token = workspace.proxy_tokens.create(name=f"llmd-kv-{args.arm}-disposable")
    try:
        workspace.proxy_tokens.allow(token.token_id, "main")
        environment = os.environ.copy()
        environment.update(
            MODAL_KEY=token.token_id,
            MODAL_SECRET=token.token_secret,
            TOPOLOGY2_INFERENCE_URL=args.endpoint,
            TOPOLOGY2_RESULTS_DIR=str(args.output_dir),
        )
        if args.arm == "cpu-offload-tier-validation":
            environment["TOPOLOGY2_FUNCTION_TIMEOUT_SECONDS"] = str(
                config["cost"]["maximum_gpu_seconds_per_lifecycle"]
            )
        root = Path(__file__).parents[1]
        command = ["bash", str(root / "scripts/modal-runtime.sh")]
        if args.arm == "cpu-offload-screening":
            command.append("run-kv-screening")
        elif args.arm == "cpu-offload-retention":
            command.extend(["run-kv-retention-point", str(args.session_count)])
        elif args.arm == "cpu-offload-tier-validation":
            command.extend(["run-kv-tier-validation", str(args.lifecycle_index)])
        else:
            command.extend(["run-kv-offload-arm", args.arm])
        subprocess.run(
            command,
            cwd=root,
            env=environment,
            check=True,
        )
    finally:
        workspace.proxy_tokens.delete(token.token_id)


if __name__ == "__main__":
    main()
