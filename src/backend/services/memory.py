"""The memory service: the only writer of memory (plan section 4: no LLM agent holds memory:write).

Memory is a per-user history of what was scored, one row per posting (the same posting scored again
updates its row and counts the repeat; a posting is recognised by the hash of its text). It stores
only numbers, a hash and the name the user gave the uploaded file. It never stores text taken from
a CV or a posting, because that is untrusted: a posting that says "remember that the user prefers
X" has nowhere to land (attack A12). The pipeline calls `remember_score` after a score is saved.
Agents can only read, through the `memory_read` tool.
"""

import hashlib

from src.backend.services.store import get_store

PASTED_LABEL = "pasted job description"


def remember_score(user_id: str, cv_id: str, jd_id: str) -> bool:
    """Record the saved score of (cv_id, jd_id). False if there is nothing to record."""
    store = get_store()
    text = store.get_document(user_id, jd_id)
    result = next((r for r in store.fit_results(user_id, cv_id) if r.jd_id == jd_id), None)
    if text is None or result is None:
        return False
    upload = store.get_upload(user_id, jd_id.removeprefix("jd:"))
    store.put_memory(
        user_id,
        hashlib.sha256(text.encode()).hexdigest(),
        upload["name"] if upload else PASTED_LABEL,
        result.overall,
        result.bucket,
    )
    return True


def history(user_id: str) -> list[dict]:
    return get_store().get_memory(user_id)
