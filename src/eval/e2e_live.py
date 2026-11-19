"""Live end-to-end run through the real backend: upload, session, /run, fetch the report.

Run: uv run python src/eval/e2e_live.py [--cv FILE] [--jd FILE ...]

Uses the backend app in-process (no server needed), your USER_ID and API_KEY from .env, the model
from LLM_PROVIDER, and the real database (APP_DB), so the report is stored and every tool call is
in the real audit log. The report is also saved to data/eval_runs/ for the record.
"""

import argparse
import re
import sys
import time
import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from src.backend.app import app
from src.config import settings
from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

DEFAULT_CV = "cv_02_ml_engineer.pdf"
DEFAULT_JDS = [
    "jd_01_northwind_ml_perception.pdf",
    "jd_05_lumen_nlp_scientist.pdf",
    "jd_08_quillbrook_ml_platform.txt",
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cv", default=DEFAULT_CV)
    ap.add_argument("--jd", action="append", help="repeat for each JD (default: 3 sample JDs)")
    args = ap.parse_args()
    if settings.api_key is None:
        print("API_KEY is not set in .env (see sample.env and scripts/add_user.py)")
        return 1
    headers = {"X-API-Key": settings.api_key.get_secret_value()}
    user = settings.user_id
    print(f"Model: {settings.active_model} (provider {settings.llm_provider}); user {user}")

    with TestClient(app) as client:

        def upload(path, kind):
            r = client.post(
                "/files",
                params={"kind": kind},
                headers=headers,
                files={"file": (path.name, path.read_bytes())},
            )
            r.raise_for_status()
            return r.json()["file_id"]

        cv = upload(CVS_DIR / args.cv, "cv")
        jds = [upload(JDS_DIR / name, "jd") for name in (args.jd or DEFAULT_JDS)]
        session = uuid.uuid4().hex
        r = client.post(
            f"/apps/job_fit/users/{user}/sessions",
            json={"session_id": session, "state": {"cv_file": cv, "jd_files": jds}},
            headers=headers,
        )
        r.raise_for_status()
        started = time.perf_counter()
        r = client.post(
            "/run",
            headers=headers,
            json={
                "app_name": "job_fit",
                "user_id": user,
                "session_id": session,
                "new_message": {"role": "user", "parts": [{"text": "rank these jobs"}]},
            },
        )
        r.raise_for_status()
        seconds = time.perf_counter() - started
        texts = [
            p["text"]
            for ev in r.json()
            for p in (ev.get("content") or {}).get("parts", [])
            if "text" in p
        ]
        answer = texts[-1] if texts else ""
        match = re.match(r"report_id: ([0-9a-f]{32})", answer)
        if not match:
            print(f"No report: {answer}")
            return 1
        report = client.get(f"/reports/{match.group(1)}", headers=headers)
        report.raise_for_status()

    out_dir = DATA_DIR / "eval_runs"
    out_dir.mkdir(exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9.-]+", "_", settings.active_model)
    out = out_dir / f"report_{slug}_{datetime.now(UTC):%Y%m%d-%H%M%S}.md"
    out.write_text(report.text, encoding="utf-8")
    print(report.text)
    print(f"[{seconds:.0f} s; {answer}]\nSaved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
