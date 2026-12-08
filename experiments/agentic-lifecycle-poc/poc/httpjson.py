"""Small JSON-over-HTTP helpers with no external dependencies."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen


class HTTPStatusError(RuntimeError):
    def __init__(self, status: int, body: dict[str, Any]):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


class _MethodPreservingRedirectHandler(HTTPRedirectHandler):
    """Repeat JSON requests across same-origin redirects without dropping POST."""

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if code not in {301, 302, 303, 307, 308}:
            return None
        source = request.full_url.split("/", 3)[:3]
        target = newurl.split("/", 3)[:3]
        if source != target:
            raise HTTPError(newurl, code, "cross-origin redirect refused", headers, fp)
        return Request(
            newurl,
            data=request.data,
            headers=dict(request.header_items()),
            origin_req_host=request.origin_req_host,
            unverifiable=True,
            method=request.get_method(),
        )


def request_json(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    timeout: float = 10,
    headers: dict[str, str] | None = None,
    preserve_method_redirects: bool = False,
) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(url, data=data, method=method)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    open_request = (
        build_opener(_MethodPreservingRedirectHandler()).open
        if preserve_method_redirects
        else urlopen
    )
    try:
        with open_request(request, timeout=timeout) as response:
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
