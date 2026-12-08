"""Deterministic OpenAI-compatible completion endpoint for local tests."""

from __future__ import annotations

import argparse
import json
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse


class FakeInferenceService:
    def __init__(self, delay_ms: int = 0, fail_prompt: str | None = None):
        self.delay_ms = delay_ms
        self.fail_prompt = fail_prompt
        self.requests: list[dict[str, Any]] = []
        self.redirect_once = False
        self._redirected_request_ids: set[str] = set()
        self._redirect_results: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def should_redirect(self, request_id: str) -> bool:
        with self._lock:
            if not self.redirect_once or request_id in self._redirected_request_ids:
                return False
            self._redirected_request_ids.add(request_id)
            return True

    def save_redirect_result(
        self, request_id: str, result: dict[str, Any]
    ) -> None:
        with self._lock:
            self._redirect_results[request_id] = result

    def redirected_result(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._redirect_results.get(request_id)

    def complete(
        self,
        body: dict[str, Any],
        request_id: str,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        model = str(body.get("model", ""))
        prompt = str(body.get("prompt", ""))
        if not model or not prompt:
            raise ValueError("model and prompt are required")
        if self.fail_prompt is not None and prompt == self.fail_prompt:
            raise RuntimeError("configured fake inference failure")
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000)
        record = {"request_id": request_id, "body": body, "headers": headers or {}}
        with self._lock:
            self.requests.append(record)
        output = f"fake-completion:{prompt}"
        return {
            "id": f"cmpl-{request_id}",
            "object": "text_completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "text": output,
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": len(prompt.split()),
                "completion_tokens": len(output.split()),
                "total_tokens": len(prompt.split()) + len(output.split()),
            },
        }


class FakeInferenceHandler(BaseHTTPRequestHandler):
    service: FakeInferenceService

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/readyz":
            self._send(HTTPStatus.OK, {"status": "ready"})
            return
        if parsed.path == "/v1/completions" and parsed.query.startswith("request_id="):
            request_id = parsed.query.removeprefix("request_id=")
            result = self.service.redirected_result(request_id)
            if result is not None:
                self._send(HTTPStatus.OK, result)
                return
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/v1/completions":
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        try:
            body = self._read_json()
            request_id = self.headers.get("X-Request-Id", "")
            if not request_id:
                raise ValueError("X-Request-Id is required")
            if self.service.should_redirect(request_id):
                result = self.service.complete(
                    body, request_id, dict(self.headers.items())
                )
                self.service.save_redirect_result(request_id, result)
                self.send_response(HTTPStatus.SEE_OTHER)
                self.send_header("Location", self.path + f"?request_id={request_id}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            result = self.service.complete(body, request_id, dict(self.headers.items()))
        except (ValueError, json.JSONDecodeError) as error:
            self._send(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        except RuntimeError as error:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return
        self._send(HTTPStatus.OK, result)

    def log_message(self, format: str, *args: object) -> None:
        return

    def _read_json(self) -> dict[str, Any]:
        size = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(size) or b"{}")

    def _send(self, status: HTTPStatus, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, sort_keys=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def make_server(
    host: str, port: int, service: FakeInferenceService
) -> ThreadingHTTPServer:
    handler = type(
        "ConfiguredFakeInferenceHandler",
        (FakeInferenceHandler,),
        {"service": service},
    )
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8082)
    parser.add_argument("--delay-ms", type=int, default=0)
    parser.add_argument("--fail-prompt")
    args = parser.parse_args()
    service = FakeInferenceService(args.delay_ms, args.fail_prompt)
    server = make_server(args.host, args.port, service)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
