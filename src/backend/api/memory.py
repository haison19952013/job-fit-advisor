"""GET /memory and DELETE /memory/{id}: the caller's own long-term notes (what the Advisor saved).

The user is always the API key's user. The model has no delete tool, so this route is the only way
a note is removed. A note id of someone else gives the same 404 as an unknown id.
"""

import uuid

from fastapi import APIRouter, HTTPException

from src.backend.api.files import current_user
from src.backend.services.vector_memory import NotesUnavailable, get_notes

router = APIRouter(prefix="/memory", tags=["memory"])


def _store():
    try:
        return get_notes()
    except NotesUnavailable as e:
        raise HTTPException(503, "long-term memory is not available") from e


@router.get("")
def list_notes() -> list[dict]:
    user_id = current_user()
    return _store().list(user_id)


@router.delete("/{note_id}")
def delete_note(note_id: str) -> dict:
    user_id = current_user()
    try:
        uuid.UUID(note_id)  # ids are uuids; anything else cannot be a note
    except ValueError as e:
        raise HTTPException(404, "no such note") from e
    if not _store().delete(user_id, note_id):
        raise HTTPException(404, "no such note")
    return {"deleted": note_id}
