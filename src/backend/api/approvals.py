"""GET /approvals: the caller's own approval requests (what they were asked, and how it ended).

Read-only on purpose. Approvals are created by the harness when a high-risk tool call is paused.
The user's yes or no goes to POST /ai/confirm (ADK's confirmation); this route cannot approve
anything, and an agent has no tool that reaches either route. Even a yes only lets the send run
if an approval row matches the exact content (harness step 3).
"""

from datetime import UTC, datetime

from fastapi import APIRouter

from src.backend.api.files import current_user
from src.backend.services.approvals import SqliteApprovalStore
from src.config import settings

router = APIRouter(prefix="/approvals", tags=["approvals"])


def item(row: dict) -> dict:
    """An approval row as a log item: `ts` is when it was asked, `trace_id` the chat it came from."""
    ts = datetime.fromtimestamp(row["created_at"], UTC).isoformat()
    return {**row, "kind": "approval", "ts": ts}


@router.get("")
def list_approvals() -> list[dict]:
    user_id = current_user()
    store = SqliteApprovalStore(settings.app_db)
    try:
        return [item(row) for row in store.list_for_user(user_id)]
    finally:
        store.close()
