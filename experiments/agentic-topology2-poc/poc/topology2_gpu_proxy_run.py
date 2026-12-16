"""Create one disposable Modal credential and run the Topology-2 harness."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import subprocess
import uuid
from pathlib import Path


AUTHORIZATION = "one-topology2-gpu-lifecycle"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--integrated-report", type=Path, required=True)
    parser.add_argument("--llmd-source", type=Path, required=True)
    parser.add_argument("--router-source", type=Path, required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    args = parser.parse_args()
    # The child runner uses the evidence directory as GOCACHE. Go requires an
    # absolute cache path, so make the wrapper's path contract explicit.
    args.output_dir = args.output_dir.resolve()
    root = Path(__file__).parents[1]
    config = json.loads((root / "topology2-gpu-config.json").read_text())
    if os.environ.get("TOPOLOGY2_GPU_RUN_AUTHORIZED") != AUTHORIZATION:
        parser.error("explicit per-run Topology-2 GPU authorization is required")
    if config.get("gpu_run_authorized") is not True:
        parser.error("the frozen Topology-2 GPU contract is not authorized")
    if importlib.metadata.version("modal") != "1.7.0":
        raise RuntimeError("Modal client must be exactly 1.7.0")

    import modal

    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    args.output_dir.chmod(0o700)
    audit_path = args.output_dir / "proxy-token-lifecycle.local.json"
    prefix = "llmd-topology2-gpu-"
    workspace = modal.Workspace.from_context()
    stale = [
        item for item in workspace.proxy_tokens.list()
        if str(getattr(item, "name", "")).startswith(prefix)
    ]
    for item in stale:
        workspace.proxy_tokens.delete(item.token_id)
    token = workspace.proxy_tokens.create(name=prefix + uuid.uuid4().hex)
    audit = {
        "schema_version": 1,
        "stale_tokens_deleted": len(stale),
        "token_created": True,
        "token_deleted": False,
        "token_id_recorded": False,
        "token_secret_recorded": False,
    }
    audit_path.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n")
    audit_path.chmod(0o600)
    try:
        workspace.proxy_tokens.allow(token.token_id, "main")
        environment = os.environ.copy()
        environment.update(
            MODAL_KEY=token.token_id,
            MODAL_SECRET=token.token_secret,
            TOPOLOGY2_RESULTS_DIR=str(args.output_dir),
            TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT=str(args.integrated_report),
            LLMD_SOURCE_ROOT=str(args.llmd_source),
            ROUTER_ROOT=str(args.router_source),
            SUBSTRATE_ROOT=str(args.substrate_source),
        )
        subprocess.run(
            ["bash", str(root / "scripts/run-topology2-gpu-bounded.sh")],
            cwd=root,
            env=environment,
            check=True,
        )
    finally:
        workspace.proxy_tokens.delete(token.token_id)
        remaining = {item.token_id for item in workspace.proxy_tokens.list()}
        if token.token_id in remaining:
            raise RuntimeError("disposable Modal credential deletion was not verified")
        audit["token_deleted"] = True
        audit["deletion_verified"] = True
        audit_path.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n")
        audit_path.chmod(0o600)


if __name__ == "__main__":
    main()
