"""Drive one submit, suspend, completion-wake, and retrieval cycle."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import uuid

from .events import emit
from .httpjson import request_json


def suspend_actor(ate_cli: str, kube_context: str, atespace: str, actor_name: str) -> None:
    emit("actor_suspend_requested", "controller", actor_atespace=atespace, actor_name=actor_name)
    subprocess.run(
        [
            ate_cli,
            "--context",
            kube_context,
            "suspend",
            "actor",
            actor_name,
            "-a",
            atespace,
            "--mode=sync",
        ],
        check=True,
    )
    emit("actor_suspended", "controller", actor_atespace=atespace, actor_name=actor_name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actor-url", default="http://localhost:8000")
    parser.add_argument("--broker-url", default="http://localhost:8081")
    parser.add_argument("--atespace", default="llm-d-agentic-poc")
    parser.add_argument("--actor-name", default="agent-1")
    parser.add_argument("--ate-cli", default="kubectl-ate")
    parser.add_argument("--kube-context", default="kind-llmd-agentic-poc")
    parser.add_argument("--delay-ms", type=int, default=5000)
    parser.add_argument("--poll-ms", type=int, default=50)
    parser.add_argument("--skip-suspend", action="store_true")
    parser.add_argument("--send-duplicate", action="store_true")
    args = parser.parse_args()

    turn_id = str(uuid.uuid4())
    _, submitted = request_json(
        "POST",
        f"{args.actor_url}/v1/turns",
        {
            "turn_id": turn_id,
            "actor_name": args.actor_name,
            "delay_ms": args.delay_ms,
            "payload": {"prompt": "mock"},
        },
    )
    request_id = submitted["request_id"]
    generation = submitted["generation"]
    if not args.skip_suspend:
        suspend_actor(args.ate_cli, args.kube_context, args.atespace, args.actor_name)

    while True:
        _, result = request_json("GET", f"{args.broker_url}/v1/requests/{request_id}")
        if result["status"] == "completed":
            break
        time.sleep(args.poll_ms / 1000)

    notification = {"request_id": request_id, "generation": generation, "status": "completed"}
    emit("notification_attempted", "controller", request_id, generation=generation, attempt=1)
    _, completed = request_json("POST", f"{args.actor_url}/v1/completions", notification)
    if args.send_duplicate:
        emit("notification_attempted", "controller", request_id, generation=generation, attempt=2)
        request_json("POST", f"{args.actor_url}/v1/completions", notification)
    print(json.dumps(completed, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
