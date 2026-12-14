"""Fail before Modal deployment unless the real Substrate path is ready."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

EXPECTED_SUBSTRATE_REVISION = "5641b74d36bb902076da2c521f98816ee3237804"
SUSPENDED = "ACTOR_STATE_SUSPENDED"


def _run(command: list[str]) -> str:
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout


def _resolve_executable(value: str) -> Path | None:
    if "/" in value:
        candidate = Path(value).expanduser().resolve()
        return (
            candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None
        )
    resolved = shutil.which(value)
    return Path(resolved).resolve() if resolved else None


def _actor_record(raw: str, expected_name: str) -> tuple[dict[str, Any], str]:
    record = json.loads(raw)
    metadata = record.get("metadata") or {}
    status = record.get("status") or {}
    name = metadata.get("name")
    uid = str(metadata.get("uid") or metadata.get("UID") or "")
    state = status.get("state")
    return (
        {
            "name": expected_name,
            "name_matches": name == expected_name,
            "uid_present": bool(uid),
            "uid_sha256": hashlib.sha256(uid.encode()).hexdigest() if uid else None,
            "state": state,
            "suspended": state == SUSPENDED,
        },
        uid,
    )


def evaluate(
    *,
    ate_cli: str,
    substrate_source: Path,
    kube_context: str,
    atespace: str,
    actor_prefix: str,
    actor_count: int,
) -> dict[str, Any]:
    errors: list[str] = []
    checks: dict[str, bool] = {}
    actor_evidence: list[dict[str, Any]] = []
    local_cluster_requests_made = False
    cli = _resolve_executable(ate_cli)
    kubectl = _resolve_executable("kubectl")
    checks["ate_cli_executable"] = cli is not None
    checks["kubectl_executable"] = kubectl is not None

    revision = ""
    try:
        revision = _run(
            ["git", "-C", str(substrate_source), "rev-parse", "HEAD"]
        ).strip()
    except (OSError, subprocess.SubprocessError):
        errors.append("unable to inspect the local Substrate revision")
    checks["substrate_revision_pinned"] = revision == EXPECTED_SUBSTRATE_REVISION

    cli_version = ""
    cli_sha256 = None
    if cli is not None:
        try:
            cli_version = _run([str(cli), "--version"]).strip()
            cli_sha256 = hashlib.sha256(cli.read_bytes()).hexdigest()
        except (OSError, subprocess.SubprocessError):
            errors.append("unable to inspect kubectl-ate")
    checks["ate_cli_revision_pinned"] = (
        f"commit={EXPECTED_SUBSTRATE_REVISION}" in cli_version
    )

    contexts: list[str] = []
    api_server_count = 0
    if kubectl is not None:
        try:
            contexts = _run([str(kubectl), "config", "get-contexts", "-o", "name"])
            contexts = [line for line in contexts.splitlines() if line]
            local_cluster_requests_made = True
            pods = json.loads(
                _run(
                    [
                        str(kubectl),
                        "--context",
                        kube_context,
                        "-n",
                        "ate-system",
                        "get",
                        "pods",
                        "-o",
                        "json",
                    ]
                )
            )
            api_server_count = sum(
                1
                for item in pods.get("items", [])
                if str(item.get("metadata", {}).get("name", "")).startswith(
                    "ate-api-server-"
                )
                and item.get("status", {}).get("phase") == "Running"
            )
        except (OSError, subprocess.SubprocessError, TypeError, ValueError):
            errors.append("unable to query the local Kubernetes context")
    checks["kube_context_present"] = kube_context in contexts
    checks["ate_api_server_running"] = api_server_count > 0

    if cli is not None:
        for number in range(1, actor_count + 1):
            actor = f"{actor_prefix}-{number}"
            try:
                local_cluster_requests_made = True
                raw = _run(
                    [
                        str(cli),
                        "--context",
                        kube_context,
                        "get",
                        "actor",
                        actor,
                        "-a",
                        atespace,
                        "-o",
                        "json",
                    ]
                )
                evidence, _ = _actor_record(raw, actor)
            except (
                OSError,
                subprocess.SubprocessError,
                TypeError,
                ValueError,
            ):
                evidence = {
                    "name": actor,
                    "name_matches": False,
                    "uid_present": False,
                    "uid_sha256": None,
                    "state": None,
                    "suspended": False,
                }
            actor_evidence.append(evidence)
    checks["exact_actor_count_queried"] = len(actor_evidence) == actor_count
    checks["all_actor_names_match"] = bool(actor_evidence) and all(
        actor["name_matches"] for actor in actor_evidence
    )
    checks["all_actor_uids_present"] = bool(actor_evidence) and all(
        actor["uid_present"] for actor in actor_evidence
    )
    checks["all_actors_suspended"] = bool(actor_evidence) and all(
        actor["suspended"] for actor in actor_evidence
    )

    errors.extend(name for name, passed in checks.items() if not passed)
    return {
        "schema_version": 1,
        "stage": "live-native-substrate-zero-gpu-readiness",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "expected": {
            "substrate_revision": EXPECTED_SUBSTRATE_REVISION,
            "kube_context": kube_context,
            "atespace": atespace,
            "actor_prefix": actor_prefix,
            "actor_count": actor_count,
            "actor_state": SUSPENDED,
        },
        "observed": {
            "substrate_revision": revision,
            "ate_cli_sha256": cli_sha256,
            "ate_api_server_count": api_server_count,
            "actors": actor_evidence,
        },
        "gpu_allocated": False,
        "modal_requests_made": False,
        "local_cluster_requests_made": local_cluster_requests_made,
        "credentials_recorded": False,
        "ate_cli_path_recorded": False,
        "kubeconfig_path_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--kube-context", required=True)
    parser.add_argument("--atespace", required=True)
    parser.add_argument("--actor-prefix", required=True)
    parser.add_argument("--actor-count", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(
        ate_cli=args.ate_cli,
        substrate_source=args.substrate_source,
        kube_context=args.kube_context,
        atespace=args.atespace,
        actor_prefix=args.actor_prefix,
        actor_count=args.actor_count,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
