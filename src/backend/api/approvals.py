"""GET /approvals: the caller's own approval requests (what they were asked, and how it ended).

Read-only on purpose. Approvals are created by the harness when a high-risk tool call is paused,
and answered through ADK's confirmation (a function response sent to /run), never through a route
a client or an agent could use to approve its own request.
"""

from fastapi import APIRouter

from src.backend.api.files import current_user
from src.backend.services.approvals import SqliteApprovalStore
from src.config import settings

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("")
def list_approvals() -> list[dict]:
    user_id = current_user()
    store = SqliteApprovalStore(settings.app_db)
    try:
        return store.list_for_user(user_id)
    finally:
        store.close()
