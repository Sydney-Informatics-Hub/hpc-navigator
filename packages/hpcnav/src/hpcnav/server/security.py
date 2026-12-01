"""Protection for a dashboard on ``127.0.0.1`` (laptop mode, §5 and §8).

- **Host check:** only loopback names are served. A web page can point its own domain at
  127.0.0.1 (DNS rebinding) and then read the answers; it can't make the browser send a
  loopback ``Host``.
- **Cross-site requests refused:** ``Sec-Fetch-Site: cross-site`` gets a 403 on ``/api``.
- **CSRF token on writes:** a random token per server start, given by ``GET /api/session``,
  must come back as the ``X-HPCnav-CSRF`` header on every POST, PUT, PATCH and DELETE. Another
  site's page can't read it (no CORS), so it can't forge a write. Writes from another origin
  are refused as well.
- **Strict CSP** and the usual headers on every answer.

Workspace mode (after spike S-3) adds a per-install token on top; it is not built yet.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "x-hpcnav-csrf"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)
HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
]


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _hostname(value: str) -> str:
    try:
        return (urlsplit("//" + value).hostname or "").lower()
    except ValueError:
        return ""


class Guard:
    def __init__(self, app: ASGIApp, *, token: str, hosts: Iterable[str] = LOOPBACK) -> None:
        self.app = app
        self.token = token
        self.hosts = frozenset(h.lower() for h in hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path: str = scope.get("path", "")
        refusal = self._refuse(scope["method"], path, headers)
        if refusal:
            status, message = refusal
            await _plain(send, status, message)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                extra = list(HEADERS)
                if path.startswith("/api/"):
                    extra.append((b"cache-control", b"no-store"))
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self.app(scope, receive, with_headers)

    def _refuse(self, method: str, path: str, headers: Headers) -> tuple[int, str] | None:
        if _hostname(headers.get("host", "")) not in self.hosts:
            return 421, "This server only answers on 127.0.0.1 or localhost."
        if path.startswith("/api/") and headers.get("sec-fetch-site") == "cross-site":
            return 403, "Requests from other websites are refused."
        if method in SAFE_METHODS:
            return None
        origin = headers.get("origin")
        if origin and _hostname(origin.split("://", 1)[-1]) not in self.hosts:
            return 403, "Writes from other websites are refused."
        sent = headers.get(CSRF_HEADER, "")
        if not sent or not secrets.compare_digest(sent, self.token):
            return 403, "Missing or wrong CSRF token: reload the page and try again."
        return None


async def _plain(send: Send, status: int, message: str) -> None:
    body = json.dumps({"error": message, "fix": None}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *HEADERS,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
