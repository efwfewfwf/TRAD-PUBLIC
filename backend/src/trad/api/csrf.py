import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

_UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _header(scope: Scope, name: bytes) -> str | None:
    headers: Iterable[tuple[bytes, bytes]] = scope.get("headers") or []
    for k, v in headers:
        if k.lower() == name:
            return v.decode("latin-1")
    return None


def origin_allowed(origin: str, host: str, allowed: frozenset[str]) -> bool:
    if origin.rstrip("/") in allowed:
        return True
    if origin.strip().lower() == "null":
        return False
    try:
        netloc = urlsplit(origin).netloc
    except ValueError:
        return False
    return bool(netloc) and netloc.lower() == host.strip().lower()


class CrossSiteWriteGuard:
    def __init__(self, app: ASGIApp, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.allowed = frozenset(o.rstrip("/") for o in allowed_origins)

    def _blocked(self, scope: Scope) -> bool:
        if scope.get("type") != "http" or str(scope.get("method", "")).upper() not in _UNSAFE:
            return False
        origin = _header(scope, b"origin")
        if origin is not None:
            return not origin_allowed(origin, _header(scope, b"host") or "", self.allowed)
        return (_header(scope, b"sec-fetch-site") or "").lower() == "cross-site"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._blocked(scope):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": "拒絕跨站請求：這個操作只能從本機的 Quant Studio 畫面送出"}).encode()
        start: dict[str, Any] = {
            "type": "http.response.start",
            "status": 403,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
        await send(start)
        await send({"type": "http.response.body", "body": body})
