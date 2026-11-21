"""Where uploaded CV and JD bytes are kept: ADK's artifact service (`FileArtifactService`).

ADK provides the store (bytes per user, atomic writes, path-safe names, a backend we can swap for
cloud storage). We add only two things around it: a fixed app name and the kind in the file name.

- One fixed app name for every file. ADK keys artifacts by app name, and the chat (`advisor`) and
  the scoring run (`scoring_run`) are different apps, so reading through a tool's own context
  would not see the chat's file. We call the service directly instead; only harness-checked tools
  (`parse_cv`, `parse_jd`) and the `/files` route do, so every read still has its scope check,
  rate limit and audit row.
- `session_id=None` plus the `user:` prefix means "this user's file, in any chat". Which chat a
  file belongs to, who owns it and its display name are in the `uploads` table (services/store.py).
- The kind is part of the name (`user:cv/<id>`, `user:jd/<id>`), so a CV can never be read as a JD.
"""

import logging
from pathlib import Path

from google.adk.artifacts.base_artifact_service import BaseArtifactService
from google.adk.artifacts.file_artifact_service import FileArtifactService
from google.adk.errors.input_validation_error import InputValidationError
from google.genai import types

from src.config import settings

log = logging.getLogger(__name__)
FILES_APP = "job_fit_files"
_MIME = {".pdf": "application/pdf", ".txt": "text/plain"}

_service: BaseArtifactService | None = None


def get_artifact_service() -> BaseArtifactService:
    """The process-wide file store. Tests swap it with `set_artifact_service`."""
    global _service
    if _service is None:
        _service = FileArtifactService(settings.artifacts_dir)
    return _service


def set_artifact_service(service: BaseArtifactService | None) -> None:
    global _service
    _service = service


def _name(kind: str, file_id: str) -> str:
    return f"user:{kind}/{file_id}"


async def put_file(user_id: str, kind: str, file_id: str, data: bytes) -> None:
    mime = _MIME.get(Path(file_id).suffix.lower(), "application/octet-stream")
    await get_artifact_service().save_artifact(
        app_name=FILES_APP,
        user_id=user_id,
        filename=_name(kind, file_id),
        artifact=types.Part(inline_data=types.Blob(data=data, mime_type=mime)),
    )


async def get_file(user_id: str, kind: str, file_id: str) -> bytes | None:
    """The user's file of this kind, or None (no such file, or a name the store refuses)."""
    try:
        part = await get_artifact_service().load_artifact(
            app_name=FILES_APP, user_id=user_id, filename=_name(kind, file_id)
        )
    except InputValidationError:
        return None
    if part is not None and not part.inline_data:
        # ADK found the file but not its metadata (the mime type), so it cannot give the bytes back
        log.warning("artifact %s/%s of %s has no readable metadata", kind, file_id, user_id)
    return part.inline_data.data if part and part.inline_data else None
