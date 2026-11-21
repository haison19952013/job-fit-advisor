"""Uploaded files are kept in ADK's artifact service (services/artifacts.py): the same bytes come
back, only the owner can read them, a CV is not a JD, and the index row never points at missing bytes.
"""
# ruff: noqa: F811  (the client fixture is imported and used as an argument)

import asyncio
from types import SimpleNamespace

import pytest

from src.backend.services import artifacts
from src.backend.services.store import get_store
from src.backend.tools.parse_tools import parse_cv, parse_jd
from src.config import settings
from tests.test_e2e_harness import ALICE, client  # noqa: F401  (client is a fixture)

CV_TEXT = b"Jane Example, Python developer with six years of backend experience."


def upload(client, headers=ALICE, kind="cv", data=CV_TEXT, name="cv.txt"):
    r = client.post("/files", params={"kind": kind}, headers=headers, files={"file": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()["file_id"]


def run(coro):
    return asyncio.run(coro)


def as_user(user):
    return SimpleNamespace(user_id=user)


def test_an_upload_is_stored_as_an_artifact_and_read_back_unchanged(client):
    file_id = upload(client)
    assert run(artifacts.get_file("alice", "cv", file_id)) == CV_TEXT
    # ADK's file store holds it under our fixed app name, the user and the kind
    stored = settings.artifacts_dir / "apps" / artifacts.FILES_APP / "users" / "alice"
    assert (stored / "artifacts" / "cv" / file_id).is_dir()


def test_the_parse_tool_reads_the_uploaded_file_for_its_owner_only(client):
    file_id = upload(client)
    mine = run(parse_cv(file_id=file_id, tool_context=as_user("alice")))
    assert mine["doc_id"] == f"cv:{file_id}" and "Jane Example" in mine["text"]
    theirs = run(parse_cv(file_id=file_id, tool_context=as_user("bob")))
    assert theirs["error"] == "file_not_found"


def test_a_cv_upload_cannot_be_read_as_a_jd(client):
    file_id = upload(client, kind="cv")
    assert (
        run(parse_jd(file_id=file_id, tool_context=as_user("alice")))["error"] == "file_not_found"
    )
    assert run(artifacts.get_file("alice", "jd", file_id)) is None


@pytest.mark.parametrize(
    "name", ["../x.txt", "..\\x.txt", "/etc/passwd", "metadata.json", "a/../b"]
)
def test_a_name_the_store_refuses_is_simply_not_found(name):
    assert run(artifacts.get_file("alice", "cv", name)) is None


def test_files_survive_a_restart(client):
    file_id = upload(client)
    artifacts.set_artifact_service(None)  # a new process starts with a fresh service object
    assert run(artifacts.get_file("alice", "cv", file_id)) == CV_TEXT
    assert run(parse_cv(file_id=file_id, tool_context=as_user("alice")))["doc_id"].endswith(file_id)


def test_no_index_row_is_written_when_the_bytes_could_not_be_stored(client, monkeypatch):
    async def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("src.backend.api.files.put_file", broken)
    before = get_store().list_uploads("alice")
    with pytest.raises(OSError):
        upload(client, name="never.txt")
    assert get_store().list_uploads("alice") == before  # nothing is listed that cannot be read


def test_windows_line_endings_are_read_as_plain_newlines(client):
    raw = b"Jane Example\r\nPython developer\r\nBackend\rExperience"
    file_id = upload(client, data=raw)
    text = run(parse_cv(file_id=file_id, tool_context=as_user("alice")))["text"]
    assert "\r" not in text
    assert "Jane Example\nPython developer\nBackend\nExperience" in text
