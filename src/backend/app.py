"""Backend entry: our own small FastAPI app. Every route it serves is listed here or in a router.

  /ai/...                  chat with the agents (api/ai.py)
  /files, /reports/{id}    upload a CV or JD, fetch a finished report (api/files.py)
  /approvals               the caller's approval requests, read only (api/approvals.py)
  /logs/...                the caller's chats and tool calls with the six harness steps (api/logs.py)
  /memory                  the caller's long-term notes: list, delete (api/memory.py)
  /healthz, /readyz, /metrics   public: alive, ready for a chat, and Prometheus counts (no user data)
Anything else is 404. Sessions are kept in `settings.session_db` (ADK's SqliteSessionService).
"""

import asyncio
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from google.adk.apps import App
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from src.backend.api import ai, approvals, files, logs, memory
from src.backend.api.middleware import ApiKeyAuthMiddleware
from src.backend.harness.users import UserStore
from src.backend.ops.readiness import readiness
from src.backend.ops.tracing import setup_tracing
from src.backend.services.database import check_file
from src.backend.services.vector_memory import notes
from src.config import settings


def get_AI_apps() -> dict[str, App]:
    """The agents this backend serves, by the name clients use in /ai routes."""
    from src.backend.agents.advisor.agent import app as advisor

    return {"advisor": advisor}


def create_app(apps: dict[str, App] | None = None) -> FastAPI:
    """Build the backend. Tests pass their own apps; production passes none (see get_AI_apps)."""
    setup_tracing()  # a no-op unless OTLP_ENDPOINT is set
    sessions = SqliteSessionService(settings.session_db)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # the embedding model can take minutes to download: load it without holding up startup
        warming = asyncio.create_task(asyncio.to_thread(notes.warm)) if apps is None else None
        yield
        if warming:
            warming.cancel()
        await sessions.close()

    backend = FastAPI(title="Candidate Job-Fit Advisor", lifespan=lifespan)
    backend.state.ai = ai.AIRuntime(get_AI_apps() if apps is None else apps, sessions)
    backend.include_router(ai.router)
    backend.include_router(files.router)
    backend.include_router(approvals.router)
    backend.include_router(logs.router)
    backend.include_router(memory.router)
    # Every route except /healthz, /metrics and the docs needs a valid X-API-Key.
    backend.add_middleware(ApiKeyAuthMiddleware, users=UserStore(settings.users_file).hash_map)

    @backend.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @backend.get("/readyz")
    def readyz() -> JSONResponse:
        """Ready for a real chat (databases writable, agents served, memory loaded), not just alive."""
        report = readiness(list(backend.state.ai.runners))
        return JSONResponse(report, status_code=200 if report["ready"] else 503)

    @backend.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return backend


if __name__ == "__main__":
    # An app.db from another layout stops the start with a plain message (nothing is changed).
    if problem := check_file(settings.app_db):
        raise SystemExit(f"Cannot start: {problem}")
    uvicorn.run("src.backend.app:app", host="127.0.0.1", port=8000)
else:
    app = create_app()
