"""Backend entry: ADK's FastAPI app plus (later) custom routers."""

from pathlib import Path

import uvicorn
from google.adk.cli.fast_api import get_fast_api_app

AGENTS_DIR = str(Path(__file__).parent / "agents")

app = get_fast_api_app(agents_dir=AGENTS_DIR, web=False, use_local_storage=False)

if __name__ == "__main__":
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000)
