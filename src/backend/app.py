"""Backend entry: ADK's FastAPI app plus custom routers."""

import uvicorn
from fastapi import Response
from google.adk.cli.fast_api import get_fast_api_app
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from src.backend.api import approvals, files
from src.backend.api.middleware import ApiKeyAuthMiddleware
from src.backend.harness.users import UserStore
from src.config import settings
from src.paths import AGENTS_DIR

app = get_fast_api_app(agents_dir=str(AGENTS_DIR), web=False, use_local_storage=False)
app.include_router(approvals.router)
app.include_router(files.router)
# Every route except /healthz and the docs needs a valid X-API-Key that matches the user named.
app.add_middleware(ApiKeyAuthMiddleware, users=UserStore(settings.users_file).hash_map)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    uvicorn.run("src.backend.app:app", host="127.0.0.1", port=8000)
