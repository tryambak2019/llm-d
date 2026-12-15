"""Authenticated streaming bridge from the qualified EPP to Modal vLLM."""

from __future__ import annotations

import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import BinaryIO
from urllib.parse import urlsplit, urlunsplit


HOP_HEADERS = {
    "authorization",
    "connection",
    "content-length",
    "host",
    "keep-alive",
    "modal-key",
    "modal-secret",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "x-llm-d-actor-name",
    "x-llm-d-actor-uid",
    "x-llm-d-atespace",
    "x-topology2-correlation-id",
}


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path.rstrip("/")
    ):
        raise ValueError("TOPOLOGY2_UPSTREAM must be an HTTPS origin")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


UPSTREAM = _origin(_required("TOPOLOGY2_UPSTREAM"))
MODAL_KEY = _required("MODAL_KEY")
MODAL_SECRET = _required("MODAL_SECRET")
SSL_CONTEXT = ssl.create_default_context()
MAX_BODY_BYTES = 2 * 1024 * 1024


def _read_chunked(stream: BinaryIO, limit: int = MAX_BODY_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        line = stream.readline(8193)
        if not line.endswith(b"\r\n") or len(line) > 8192:
            raise ValueError("invalid chunk header")
        try:
            size = int(line[:-2].split(b";", 1)[0], 16)
        except ValueError as error:
            raise ValueError("invalid chunk size") from error
        if size == 0:
            while True:
                trailer = stream.readline(8193)
                if trailer == b"\r\n":
                    return b"".join(chunks)
                if not trailer.endswith(b"\r\n") or len(trailer) > 8192:
                    raise ValueError("invalid chunk trailer")
        total += size
        if total > limit:
            raise ValueError("request body too large")
        chunk = stream.read(size)
        if len(chunk) != size or stream.read(2) != b"\r\n":
            raise ValueError("truncated chunk")
        chunks.append(chunk)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _body(self) -> bytes:
        transfer_encoding = self.headers.get("Transfer-Encoding", "").lower()
        if "chunked" in {item.strip() for item in transfer_encoding.split(",")}:
            return _read_chunked(self.rfile)
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("invalid content length")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("truncated request body")
        return body

    def do_GET(self) -> None:
        if self.path == "/health/ready":
            body = b'{"status":"ready"}\n'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self) -> None:
        started = time.monotonic()
        correlation = self.headers.get("X-Topology2-Correlation-ID", "")
        correlation_sha256 = (
            hashlib.sha256(correlation.encode()).hexdigest() if correlation else ""
        )
        try:
            body = self._body()
        except (OSError, ValueError):
            self.send_error(400, "invalid request body")
            self.close_connection = True
            return
        headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() not in HOP_HEADERS
        }
        headers.update({"Modal-Key": MODAL_KEY, "Modal-Secret": MODAL_SECRET})
        request = urllib.request.Request(
            UPSTREAM + self.path,
            data=body,
            headers=headers,
            method="POST",
        )
        status = 502
        try:
            with urllib.request.urlopen(
                request, timeout=220, context=SSL_CONTEXT
            ) as response:
                status = response.status
                self.send_response(response.status)
                for name, value in response.headers.items():
                    if name.lower() not in HOP_HEADERS:
                        self.send_header(name, value)
                self.send_header("Connection", "close")
                self.end_headers()
                while chunk := response.read(64 * 1024):
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except urllib.error.HTTPError as error:
            status = error.code
            payload = error.read()
            self.send_response(error.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
        except (OSError, TimeoutError):
            payload = b'{"error":"upstream unavailable"}\n'
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
        finally:
            self.close_connection = True
            print(
                json.dumps(
                    {
                        "event": "topology2_gpu_bridge_request",
                        "method": "POST",
                        "path": self.path.split("?", 1)[0],
                        "status": status,
                        "elapsed_ms": round((time.monotonic() - started) * 1000),
                        "correlation_sha256": correlation_sha256,
                        "credentials_recorded": False,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
    print(
        json.dumps(
            {
                "event": "topology2_gpu_bridge_ready",
                "upstream_host": urlsplit(UPSTREAM).hostname,
                "credentials_recorded": False,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            json.dumps(
                {
                    "event": "topology2_gpu_bridge_fatal",
                    "error_type": type(error).__name__,
                }
            ),
            file=sys.stderr,
        )
        raise
