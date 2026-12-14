"""Small JSON-over-HTTP helper with explicit status errors."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class HTTPStatusError(RuntimeError):
    def __init__(
        self,
        status: int,
        body: dict[str, Any],
        *,
        reason: str | None = None,
        response_headers: dict[str, str] | None = None,
    ):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body
        self.reason = reason
        self.response_headers = dict(response_headers or {})


def request_json(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    timeout: float = 10,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(url, data=data, method=method)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except HTTPError as error:
        try:
            raw = error.read()
            response_headers = dict(error.headers.items())
            try:
                payload = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                payload = {"error": raw.decode(errors="replace") or error.reason}
        finally:
            error.close()
        raise HTTPStatusError(
            error.code,
            payload,
            reason=str(error.reason),
            response_headers=response_headers,
        ) from error
