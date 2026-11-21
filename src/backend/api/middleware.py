"""API-key auth for the backend (harness step 2 for people; blocks cross-user access, A13).

ADK's routes take `user_id` from the URL path or the request body, both chosen by the client.
This middleware maps an `X-API-Key` to exactly one user and rejects any request that names a
different user. Pure ASGI (not BaseHTTPMiddleware) so the contextvar it sets reaches the plugin.
"""

import json
import re
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.backend.harness.context import current_user_key
from src.backend.harness.users import hash_key

# /metrics is scraped by Prometheus without a key; it holds only counts by agent, tool and step.
PUBLIC_PATHS = {"/healthz", "/metrics", "/docs", "/openapi.json", "/redoc"}
USER_IN_PATH = re.compile(r"/users/([^/]+)")
RUN_PATHS = {"/run", "/run_sse"}  # ADK takes user_id in the JSON body for these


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
        user = self.users().get(hash_key(key)) if key else None
        if user is None:
            await self._reject(scope, send, 401, "missing or invalid API key")
            return

        match = USER_IN_PATH.search(scope["path"])
        if match and match.group(1) != user:
            await self._reject(scope, send, 403, "API key is not valid for that user")
            return

        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] in RUN_PATHS:
            body = await self._read_body(receive)
            if _body_user(body) not in (None, user):
                await self._reject(scope, send, 403, "API key is not valid for that user")
                return
            receive = _replay(body, receive)

        token = current_user_key.set(key)
        try:
            await self.app(scope, receive, send)
        finally:
            current_user_key.reset(token)

    @staticmethod
    async def _read_body(receive: Receive) -> bytes:
        chunks, more = [], True
        while more:
            msg = await receive()
            chunks.append(msg.get("body", b""))
            more = msg.get("more_body", False)
        return b"".join(chunks)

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


def _body_user(body: bytes) -> str | None:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        return None  # not JSON: ADK will reject it itself
    return data.get("user_id") if isinstance(data, dict) else None


def _replay(body: bytes, original: Receive) -> Receive:
    sent = False

    async def receive() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await original()  # e.g. http.disconnect

    return receive
