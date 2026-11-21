"""Explain one audit row as the six harness steps, in plain words (for the Logs page).

The audit log stores one row per tool call: the step that stopped it (or "passed"), the code, and
for an allowed call how the tool ended. Steps 1 to 4 run in a fixed order, so the row tells what
happened at every step: the steps before the denying one passed, the ones after it never ran.
Step 5 (audit) is the row itself. Step 6 (execute) is `result_status` and `latency_ms`.

What is NOT stored, and so not shown: details of a step that passed (how many rate-limit tokens were
left, which scopes were checked).
"""

from src.backend.harness.errors import Step

PASSED, DENIED, PENDING, SKIPPED, ERROR = (
    "passed",
    "denied",
    "pending_approval",
    "not_reached",
    "error",
)

LABELS = {
    Step.VALIDATE: "Arguments",
    Step.AUTH: "Who is calling",
    Step.SCOPES: "Permission",
    Step.RATE_LIMIT: "Rate limit",
    Step.AUDIT: "Audit log",
    Step.EXECUTE: "Run the tool",
}

# What each denial code means, for a person (the audit row keeps only the short code).
CODE_TEXT = {
    "unknown_tool": "the tool is not registered",
    "invalid_arguments": "the arguments did not match the tool's schema",
    "unknown_agent": "the agent has no permission set",
    "bad_user_key": "the user's API key was missing or wrong",
    "user_mismatch": "the key belongs to a different user",
    "missing_scope": "the agent does not hold the permission this tool needs",
    "user_missing_scope": "you do not hold the permission this tool needs",
    "approval_requested": "this action needs your approval; it waits for your answer",
    "approval_rejected": "you said no",
    "approval_expired": "the approval ran out of time",
    "approval_invalid": "the approval did not match the content",
    "approval_consumed": "the approval was already used",
    "approval_unavailable": "the approval store could not be reached",
    "approval_payload_unresolved": "the content to approve could not be worked out",
    "rate_limited": "too many calls in a short time",
    "audit_unavailable": "the audit log could not be written, so the call was refused",
}

_ORDER = [Step.VALIDATE, Step.AUTH, Step.SCOPES, Step.RATE_LIMIT]


def steps_of(row: dict) -> list[dict]:
    """The six steps of one audit row: [{step, label, status, detail}]."""
    denied_at = None if row["decision"] == "allow" else row["step"]
    stopped = _ORDER.index(denied_at) if denied_at in _ORDER else len(_ORDER)
    if row.get("code") == "approval_consumed":
        stopped = len(_ORDER)  # refused after the rate limit step had already run
    out = []
    for step in _ORDER:
        if denied_at is None:
            status, detail = PASSED, ""
        elif step == denied_at:
            code = row.get("code") or ""
            status = PENDING if code == "approval_requested" else DENIED
            detail = CODE_TEXT.get(code, code)
        elif _ORDER.index(step) < stopped:
            status, detail = PASSED, ""
        else:
            status, detail = SKIPPED, ""
        out.append((step, status, detail))
    out.append((Step.AUDIT, PASSED, "recorded"))  # the row exists, so this step ran
    out.append((Step.EXECUTE, *_execute(row, denied_at)))
    return [{"step": str(s), "label": LABELS[s], "status": st, "detail": d} for s, st, d in out]


def _execute(row: dict, denied_at: str | None) -> tuple[str, str]:
    if denied_at is not None:
        return SKIPPED, ""
    result = row.get("result_status")
    ms = row.get("latency_ms")
    took = f" in {ms:.0f} ms" if ms is not None else ""
    if result is None:
        return PASSED, "no result recorded yet"
    if result == "ok":
        return PASSED, f"finished{took}"
    return ERROR, f"{result}{took}"
