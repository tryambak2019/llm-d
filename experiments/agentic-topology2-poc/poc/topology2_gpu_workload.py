"""One bounded native tool lifecycle through the real Topology-2 router."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .external_loop import ExternalLoop
from .httpjson import request_json
from .native_inference import NativeResponsesInference
from .substrate_experiment import BackgroundProcess, actor_metadata, wait_ready


def run(
    *,
    output_dir: Path,
    base_url: str,
    model: str,
    token: str,
    atespace: str,
    actor: str,
    expected_uid: str,
    ate_cli: str,
    context: str,
    actor_port: int,
    timeout: float,
) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata = actor_metadata(ate_cli, context, atespace, actor)
    if metadata["actor_uid"] != expected_uid:
        raise ValueError("actor UID does not match the frozen GPU contract")
    actor_url = f"http://127.0.0.1:{actor_port}"
    inference = NativeResponsesInference(
        base_url,
        model,
        headers={"Authorization": f"Bearer {token}"},
        timeout=timeout,
        max_output_tokens=256,
        enable_thinking=False,
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        seed=0,
    )
    database = output_dir / "topology2-gpu-loop.local.sqlite"
    loop = ExternalLoop(str(database), inference)
    try:
        with BackgroundProcess(
            [
                ate_cli,
                "--context",
                context,
                "proxy",
                "actor",
                actor,
                f"{actor_port}:8080",
                "-a",
                atespace,
            ]
        ) as process:
            wait_ready(f"{actor_url}/readyz", process)
            loop.register_session(
                atespace,
                actor,
                actor,
                expected_uid,
                1,
                actor_url,
                1,
            )
            result = loop.run_tool_turn(
                atespace,
                actor,
                "Call state_put exactly once with key 'workspace' and value "
                "'topology2-gpu-qualified'. Do not answer before calling it.",
                "topology2-gpu-turn",
            )
            _, state = request_json(
                "GET", f"{actor_url}/v1/state/workspace", timeout=30
            )
            history = loop.read_history(atespace, actor)
    finally:
        loop.close()
    checks = {
        "tool_call_completed": bool(result.get("tool_call_id")),
        "durable_actor_effect": state.get("value") == "topology2-gpu-qualified",
        "continuation_completed": bool(result.get("output")),
        "history_complete": [item["role"] for item in history]
        == ["user", "assistant_tool_call", "tool", "assistant"],
    }
    errors = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "topology2-gpu-bounded-tool-lifecycle",
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "checks": checks,
        "actor": {"atespace": atespace, "name": actor, "uid": expected_uid},
        "tool_call_id_sha256": __import__("hashlib").sha256(
            str(result.get("tool_call_id", "")).encode()
        ).hexdigest(),
        "response_text_recorded": False,
        "token_recorded": False,
        "credentials_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--atespace", required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--actor-uid", required=True)
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--context", required=True)
    parser.add_argument("--actor-port", type=int, default=8701)
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    token = args.token_file.read_text(encoding="utf-8").strip()
    result = run(
        output_dir=args.output_dir,
        base_url=args.base_url,
        model=args.model,
        token=token,
        atespace=args.atespace,
        actor=args.actor,
        expected_uid=args.actor_uid,
        ate_cli=args.ate_cli,
        context=args.context,
        actor_port=args.actor_port,
        timeout=args.timeout,
    )
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
