"""Small JSON-over-HTTP helpers with no external dependencies."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class HTTPStatusError(RuntimeError):
    def __init__(self, status: int, body: dict[str, Any]):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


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
            raw = response.read()
            try:
                payload = json.loads(raw or b"{}")
            except json.JSONDecodeError as error:
                content_type = response.headers.get("Content-Type", "")
                raise ValueError(
                    f"non-JSON HTTP {response.status} response "
                    f"(content-type={content_type!r}, bytes={len(raw)})"
                ) from error
            return response.status, payload
    except HTTPError as error:
        try:
            payload = json.loads(error.read() or b"{}")
        finally:
            error.close()
        raise HTTPStatusError(error.code, payload) from error
