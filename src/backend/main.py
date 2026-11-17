"""Backend entry: ADK's FastAPI app plus custom routers."""

import uvicorn
from google.adk.cli.fast_api import get_fast_api_app

from src.backend.api import approvals
from src.paths import AGENTS_DIR

app = get_fast_api_app(agents_dir=str(AGENTS_DIR), web=False, use_local_storage=False)
app.include_router(approvals.router)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run("src.backend.main:app", host="127.0.0.1", port=8000)
