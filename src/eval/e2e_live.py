"""Live end-to-end run through the real backend: upload, session, /run, fetch the report.

Run: uv run python src/eval/e2e_live.py [--cv FILE] [--jd FILE ...] [--apply [--reject]]

With --apply the Application agent then drafts an email for the first JD, the run pauses for
approval, and the script answers it (yes, or no with --reject) the way the frontend does.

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

import httpx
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


def _run(client, headers, user, session, message):
    r = client.post(
        "/run",
        headers=headers,
        json={
            "app_name": "application",
            "user_id": user,
            "session_id": session,
            "new_message": message,
        },
    )
    r.raise_for_status()
    return r.json()


def apply_for(client, headers, user, jd_file, approve):
    session = uuid.uuid4().hex
    client.post(
        f"/apps/application/users/{user}/sessions",
        json={"session_id": session, "state": {"jd_file": jd_file}},
        headers=headers,
    ).raise_for_status()
    events = _run(client, headers, user, session, {"role": "user", "parts": [{"text": "apply"}]})
    parts = [p for ev in events for p in (ev.get("content") or {}).get("parts", [])]
    request = next(
        (
            p["functionCall"]
            for p in parts
            if p.get("functionCall", {}).get("name") == "adk_request_confirmation"
        ),
        None,
    )
    if request is None:
        print(
            "The agent did not reach an approval request:",
            [p.get("text") for p in parts if p.get("text")],
        )
        return
    approvals = client.get("/approvals", headers=headers).json()
    mine = next(
        a
        for a in approvals
        if a["id"] == request["args"]["toolConfirmation"]["payload"]["approval_id"]
    )
    print(f"\nWAITING FOR APPROVAL ({mine['status']}): to {mine['payload']['to']}")
    print(f"Subject: {mine['payload']['subject']}\n{mine['payload']['body']}\n")
    answer = {
        "functionResponse": {
            "name": "adk_request_confirmation",
            "id": request["id"],
            "response": {"confirmed": approve},
        }
    }
    events = _run(client, headers, user, session, {"role": "user", "parts": [answer]})
    texts = [
        p["text"]
        for ev in events
        for p in (ev.get("content") or {}).get("parts", [])
        if "text" in p
    ]
    print(f"You answered {'yes' if approve else 'no'}. Agent: {texts[-1] if texts else ''}")


def chat_flow(args, headers, user) -> int:
    """The chat page's flow, without the browser: attach, ask to score, ask about it, apply."""
    from src.frontend.client import BackendClient

    class InProcess(httpx.BaseTransport):
        def __init__(self, client):
            self.client = client

        def handle_request(self, request):
            request.read()  # an upload is a streamed multipart body
            r = self.client.request(
                request.method,
                request.url.path,
                params=dict(request.url.params),
                content=request.content,
                headers={k: v for k, v in request.headers.items() if k != "host"},
            )
            return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    with TestClient(app) as raw:
        chat = BackendClient("http://test", InProcess(raw), headers["X-API-Key"], user)
        sid = chat.new_chat()  # files are attached to a chat, so it exists first
        chat.upload(args.cv, (CVS_DIR / args.cv).read_bytes(), "cv", sid)
        names = args.jd or DEFAULT_JDS
        for name in names:
            chat.upload(name, (JDS_DIR / name).read_bytes(), "jd", sid)
        notes = f"[attached CV: {args.cv}]" + "".join(
            f"[attached job description: {n}]" for n in names
        )
        steps = [
            f"Please score these jobs for me. {notes}",
            "Which job is the best fit and why?",
            "What jobs have I scored before, and how many times each?",
        ]
        if args.research:
            steps.append(f"What is {args.research} like as a company? Where did you find that?")
        if args.apply:
            steps.append("Apply to the best job.")
        for text in steps:
            started = time.perf_counter()
            from src.frontend.client import steps_of

            def show(event):
                for kind, tool in steps_of(event):
                    print(f"   ... {kind} {tool}")

            turn = chat.chat_turn(sid, text, on_event=show)
            print(f"\nYOU: {text}\nADVISOR ({time.perf_counter() - started:.0f} s): {turn['text']}")
            if turn["report_id"]:
                print(f"[report {turn['report_id']} shown under the reply]")
            if turn["apply_jd"]:
                started_apply = chat.start_apply(turn["apply_jd"])
                request = started_apply["confirmation"]
                if request is None:
                    print("[no approval request:", started_apply["text"], "]")
                    continue
                mine = next(a for a in chat.list_approvals() if a["id"] == request["approval_id"])
                p = mine["payload"]
                print(f"[APPROVAL CARD] to {p['to']} | {p['subject']}\n{p['body']}")
                result = chat.answer_approval(
                    started_apply["session_id"], request["call_id"], not args.reject
                )
                print(f"[you clicked {'Reject' if args.reject else 'Approve'}] {result}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cv", default=DEFAULT_CV)
    ap.add_argument("--jd", action="append", help="repeat for each JD (default: 3 sample JDs)")
    ap.add_argument(
        "--chat", action="store_true", help="drive the chat agent instead of the pipeline"
    )
    ap.add_argument("--research", help="with --chat: also ask the advisor to research this company")
    ap.add_argument("--apply", action="store_true", help="also draft and send an application")
    ap.add_argument("--reject", action="store_true", help="with --apply: answer no to the approval")
    args = ap.parse_args()
    if settings.api_key is None:
        print("API_KEY is not set in .env (see sample.env and scripts/add_user.py)")
        return 1
    headers = {"X-API-Key": settings.api_key.get_secret_value()}
    user = settings.user_id
    print(f"Model: {settings.active_model} (provider {settings.llm_provider}); user {user}")

    if args.chat:
        return chat_flow(args, headers, user)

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
            f"/apps/workflow/users/{user}/sessions",
            json={"session_id": session, "state": {"cv_file": cv, "jd_files": jds}},
            headers=headers,
        )
        r.raise_for_status()
        started = time.perf_counter()
        r = client.post(
            "/run",
            headers=headers,
            json={
                "app_name": "workflow",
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
        if args.apply:
            apply_for(client, headers, user, jds[0], approve=not args.reject)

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
