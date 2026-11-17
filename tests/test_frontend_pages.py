"""Drive the Streamlit Approvals page against the real backend app (in-process, via the client)."""

import httpx
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

import src.frontend.client as fc
from src.backend.app import app
from src.paths import FRONTEND_DIR

PAGE = FRONTEND_DIR / "pages" / "2_Approvals.py"


def test_approvals_page_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB", str(tmp_path / "t.db"))
    api = TestClient(app, headers={"X-API-Key": "alice-key"})

    class InProcess(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            r = api.request(
                request.method,
                request.url.path,
                params=dict(request.url.params),
                content=request.content,
                headers={
                    "content-type": "application/json",
                    "x-api-key": request.headers["x-api-key"],
                },
            )
            return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    orig = fc.BackendClient.__init__
    monkeypatch.setattr(
        fc.BackendClient,
        "__init__",
        lambda self, base_url=fc.BASE_URL, transport=None: orig(
            self, "http://test", InProcess(), api_key="alice-key"
        ),
    )

    at = AppTest.from_file(str(PAGE), default_timeout=30).run()
    assert not at.exception
    at.button[0].click().run()  # Create demo approval
    assert [b.label for b in at.button] == ["Create demo approval", "Approve", "Reject"]
    at.button[1].click().run()  # Approve
    assert not at.exception
    assert (
        api.get("/approvals", params={"status": "approved"}).json()[0]["action"]
        == "send_application_email"
    )
    assert at.info[0].value == "No pending approvals."
