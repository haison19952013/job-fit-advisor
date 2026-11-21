"""POST /files (upload a CV or JD) and GET /reports/{id} (fetch a finished report).

Kept deliberately small. The auth middleware has already required a valid API key; these routes
look up which user that key belongs to and only ever touch that user's own files and reports.
Uploaded bytes are untrusted: the type is checked by content, the size is capped, and the stored
name is a fresh random id, never the client's file name.
"""

import re
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse

from src.backend.harness.context import current_user_key
from src.backend.harness.users import UserStore
from src.backend.services.artifacts import put_file
from src.backend.services.store import get_store
from src.config import settings

router = APIRouter(tags=["files"])
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_USER_DIR = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _display_name(filename: str | None) -> str:
    """The name shown in chat: a plain base name, no control or markup characters."""
    base = re.split(r"[\\/]", filename or "")[-1]
    clean = re.sub(r"[^A-Za-z0-9 ._()-]", "_", base).strip()[:60]
    return clean or "file"


def current_user() -> str:
    user_id = UserStore(settings.users_file).lookup(current_user_key.get())
    if user_id is None or not _USER_DIR.fullmatch(user_id):
        raise HTTPException(401, "unknown user")
    return user_id


@router.post("/files")
async def upload_file(
    file: UploadFile,
    kind: Literal["cv", "jd"],
    chat: str = Query("", pattern=r"^([0-9a-f]{32})?$"),
) -> dict:
    user_id = current_user()
    suffix = (
        "." + (file.filename or "").rsplit(".", 1)[-1].lower()
        if "." in (file.filename or "")
        else ""
    )
    if suffix not in (".pdf", ".txt"):
        raise HTTPException(415, "only .pdf and .txt files are accepted")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file is larger than 5 MB")
    if not data:
        raise HTTPException(422, "file is empty")
    if suffix == ".pdf" and data[:5] != b"%PDF-":
        raise HTTPException(415, "not a PDF file")
    if suffix == ".txt" and b"\x00" in data:
        raise HTTPException(415, "not a text file")
    file_id = f"{uuid.uuid4().hex}{suffix}"
    # The bytes go to ADK's artifact service, under the kind (a CV is not readable by parse_jd,
    # and back); the index row comes last, so a listed file always has its bytes.
    await put_file(user_id, kind, file_id, data)
    get_store().put_upload(user_id, file_id, kind, _display_name(file.filename), chat)
    return {"file_id": file_id, "kind": kind, "bytes": len(data)}


@router.get("/reports/{report_id}", response_class=PlainTextResponse)
def get_report(report_id: str) -> PlainTextResponse:
    user_id = current_user()
    if not re.fullmatch(r"[0-9a-f]{32}", report_id):
        raise HTTPException(404, "report not found")
    markdown = get_store().get_report(user_id, report_id)
    if markdown is None:
        raise HTTPException(404, "report not found")  # also what another user's report returns
    return PlainTextResponse(markdown, media_type="text/markdown")
