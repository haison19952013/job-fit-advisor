"""API-key auth for the backend (harness step 2 for people).

Every request must carry an `X-API-Key` that maps to exactly one user. The user is never taken
from the URL or the body: routes look the user up from the key (`files.current_user()`), so there
is no way to name another user (A13). This middleware only checks the key and puts it where the
harness can read it. Pure ASGI (not BaseHTTPMiddleware) so the contextvar it sets reaches the plugin.
"""

import json
from collections.abc import Callable

from starlette.types import ASGIApp, Receive, Scope, Send

from src.backend.harness.context import current_user_key
from src.backend.harness.users import hash_key

# /metrics is scraped by Prometheus without a key; it holds only counts by agent, tool and step.
PUBLIC_PATHS = {"/healthz", "/readyz", "/metrics", "/docs", "/openapi.json", "/redoc"}


class ApiKeyAuthMiddleware:
    def __init__(self, app: ASGIApp, users: Callable[[], dict[str, str]]):
        """`users()` returns {sha256(api_key): user_id}; read per request so it can change."""
        self.app = app
        self.users = users

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or scope.get("path") in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return

        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        key = headers.get("x-api-key")
        if not key or self.users().get(hash_key(key)) is None:
            await self._reject(scope, send, 401, "missing or invalid API key")
            return

        token = current_user_key.set(key)
        try:
            await self.app(scope, receive, send)
        finally:
            current_user_key.reset(token)

    @staticmethod
    async def _reject(scope: Scope, send: Send, status: int, message: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4000 + status})
            return
        body = json.dumps({"error": message}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})
