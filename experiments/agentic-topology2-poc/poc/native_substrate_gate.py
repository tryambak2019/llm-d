"""Drive real Substrate actors through a synthetic native Responses API fixture."""

from __future__ import annotations

import argparse
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .native_inference import NativeResponsesInference
from .substrate_causal_gate import run


class NativeFixture:
    """Protocol fixture, deliberately not an LLM or inference simulator."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 0
        self.requests: list[dict[str, Any]] = []

    def respond(self, request: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            sequence = self._next_id
            response_id = f"fixture-response-{sequence}"
            self.requests.append(request)
        if "previous_response_id" in request:
            item = request.get("input", [{}])[0]
            if item.get("type") != "function_call_output":
                raise ValueError("continuation must contain function_call_output")
            return {
                "id": response_id,
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "Native response continuation completed.",
                            }
                        ],
                    }
                ],
            }

        prompt = request.get("input")
        if not isinstance(prompt, str):
            raise TypeError("initial input must be text")
        match = re.search(r"value '([^']+)'", prompt)
        if match is None:
            raise ValueError("fixture prompt lacks an explicit value")
        return {
            "id": response_id,
            "output": [
                {
                    "type": "function_call",
                    "call_id": f"fixture-call-{sequence}",
                    "name": "state_put",
                    "arguments": json.dumps(
                        {"key": "workspace", "value": match.group(1)},
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                }
            ],
        }


@contextmanager
def serve_fixture(fixture: NativeFixture) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                if self.path != "/v1/responses":
                    raise ValueError(f"unexpected path: {self.path}")
                response = fixture.respond(request)
                encoded = json.dumps(response).encode()
                self.send_response(200)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                encoded = json.dumps({"error": str(error)}).encode()
                self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actors", type=int, default=5)
    parser.add_argument("--actor-prefix", default="topology2-agent")
    parser.add_argument("--atespace", default="llm-d-agentic-topology2")
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--kube-context", default="kind-llmd-agentic-poc")
    parser.add_argument("--actor-port-base", type=int, default=8500)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/native-substrate-gate")
    )
    args = parser.parse_args()
    fixture = NativeFixture()
    with serve_fixture(fixture) as base_url:
        evidence = run(
            args.output_dir,
            actors=args.actors,
            actor_prefix=args.actor_prefix,
            atespace=args.atespace,
            ate_cli=args.ate_cli,
            substrate_source=args.substrate_source,
            context=args.kube_context,
            actor_port_base=args.actor_port_base,
            inference=NativeResponsesInference(base_url, "synthetic-protocol-fixture"),
            stage="native-responses-real-substrate-protocol-gate",
            scope=(
                "native OpenAI Responses API objects -> validated dispatch -> real "
                "Agent Substrate actor -> durable result -> previous_response_id "
                "continuation; synthetic protocol fixture, no model, LLM, or GPU"
            ),
        )
    transcript = {
        "schema_version": 1,
        "fixture": "synthetic-native-responses-protocol; not an LLM",
        "request_count": len(fixture.requests),
        "requests": fixture.requests,
    }
    (args.output_dir / "native-protocol-transcript.json").write_text(
        json.dumps(transcript, indent=2, sort_keys=True) + "\n"
    )
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
