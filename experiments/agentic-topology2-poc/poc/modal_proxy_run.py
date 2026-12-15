"""Run one live arm with an in-memory, main-scoped disposable proxy token."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import subprocess
import uuid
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
            "live-native",
        ],
        required=True,
    )
    parser.add_argument("--session-count", type=int)
    parser.add_argument("--lifecycle-index", type=int, choices=(1, 2))
    parser.add_argument("--endpoint")
    parser.add_argument("--preflight-report", type=Path)
    parser.add_argument("--integrated-preflight-report", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.arm == "cpu-offload-retention" and args.session_count is None:
        parser.error("--session-count is required for the retention arm")
    if args.arm == "cpu-offload-tier-validation" and args.lifecycle_index is None:
        parser.error("--lifecycle-index is required for the tier validation arm")
    if args.arm != "live-native" and not args.endpoint:
        parser.error("--endpoint is required for this arm")
    if args.arm == "live-native" and args.preflight_report is None:
        parser.error("--preflight-report is required for the live-native arm")
    if args.arm == "live-native" and args.integrated_preflight_report is None:
        parser.error(
            "--integrated-preflight-report is required for the live-native arm"
        )
    if args.arm == "live-native" and (
        os.environ.get("TOPOLOGY2_GPU_RUN_AUTHORIZED") != "one-live-native-lifecycle"
    ):
        parser.error("explicit per-run GPU authorization is required")

    import modal

    config = json.loads(
        (Path(__file__).parents[1] / "kv-tier-validation-config.json").read_text()
    )
    if args.arm in {"cpu-offload-tier-validation", "live-native"} and (
        importlib.metadata.version("modal") != config["modal_client_version"]
    ):
        raise RuntimeError("Modal client version does not match the frozen contract")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    token_audit = args.output_dir / "proxy-token-lifecycle.local.json"
    token_prefix = f"llmd-topology2-{args.arm}-"
    workspace = modal.Workspace.from_context()
    stale = [
        candidate
        for candidate in workspace.proxy_tokens.list()
        if str(getattr(candidate, "name", "")).startswith(token_prefix)
    ]
    for candidate in stale:
        workspace.proxy_tokens.delete(candidate.token_id)
    token = workspace.proxy_tokens.create(
        name=token_prefix + uuid.uuid4().hex
    )
    token_audit.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "stale_tokens_deleted": len(stale),
                "token_created": True,
                "token_deleted": False,
                "token_id_recorded": False,
                "token_secret_recorded": False,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    token_audit.chmod(0o600)
    try:
        workspace.proxy_tokens.allow(token.token_id, "main")
        environment = os.environ.copy()
        environment.update(
            MODAL_KEY=token.token_id,
            MODAL_SECRET=token.token_secret,
            TOPOLOGY2_RESULTS_DIR=str(args.output_dir),
        )
        if args.endpoint:
            environment["TOPOLOGY2_INFERENCE_URL"] = args.endpoint
        if args.arm == "cpu-offload-tier-validation":
            environment["TOPOLOGY2_FUNCTION_TIMEOUT_SECONDS"] = str(
                config["cost"]["maximum_gpu_seconds_per_lifecycle"]
            )
        root = Path(__file__).parents[1]
        if args.arm == "live-native":
            integrated = json.loads(args.integrated_preflight_report.read_text())
            if (
                integrated.get("stage") != "integrated-topology2-pre-gpu-gate"
                or integrated.get("status") != "passed"
                or integrated.get("gpu_allocated") is not False
            ):
                raise RuntimeError("integrated Topology 2 pre-GPU gate did not pass")
            live_config = json.loads((root / "modal-config.json").read_text())
            environment.update(
                TOPOLOGY2_PREFLIGHT_REPORT=str(args.preflight_report),
                TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT=str(
                    args.integrated_preflight_report
                ),
                TOPOLOGY2_INFERENCE_MODEL=live_config["model"],
            )
            command = ["bash", str(root / "scripts/run-live-native-bounded.sh")]
        else:
            command = ["bash", str(root / "scripts/modal-runtime.sh")]
        if args.arm == "cpu-offload-screening":
            command.append("run-kv-screening")
        elif args.arm == "cpu-offload-retention":
            command.extend(["run-kv-retention-point", str(args.session_count)])
        elif args.arm == "cpu-offload-tier-validation":
            command.extend(["run-kv-tier-validation", str(args.lifecycle_index)])
        elif args.arm != "live-native":
            command.extend(["run-kv-offload-arm", args.arm])
        subprocess.run(
            command,
            cwd=root,
            env=environment,
            check=True,
        )
    finally:
        workspace.proxy_tokens.delete(token.token_id)
        remaining = {
            candidate.token_id for candidate in workspace.proxy_tokens.list()
        }
        if token.token_id in remaining:
            raise RuntimeError("disposable Modal proxy token deletion was not verified")
        audit = json.loads(token_audit.read_text())
        audit["token_deleted"] = True
        audit["deletion_verified"] = True
        token_audit.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n")
        token_audit.chmod(0o600)


if __name__ == "__main__":
    main()
