"""generate_report: render the saved fit results for one CV into a stored Markdown report.

It reads only this user's saved results (written by save_fit_result, so already evidence-checked),
stores the Markdown, and returns the report id and the ranking, not the text: the report contains
quotes from untrusted documents, so it goes to the user's screen, not back into a model's context.
"""

import uuid
from typing import Annotated, Literal

from google.adk.tools import ToolContext
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import RateLimit, ToolSpec
from src.backend.services.report import rank, render_report
from src.backend.services.store import get_store

MAX_JDS = 10
JdId = Annotated[str, Field(pattern=r"^jd:[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")]


class ReportArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cv_id: str = Field(pattern=r"^cv:[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")
    jd_ids: list[JdId] = Field(min_length=1, max_length=MAX_JDS)
    format: Literal["md"] = "md"

    @field_validator("jd_ids")
    @classmethod
    def _unique(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("jd_ids must be unique")
        return ids


def generate_report(
    cv_id: str,
    jd_ids: list[str],
    format: str = "md",
    tool_context: ToolContext | None = None,
) -> dict:
    """Build the ranked Markdown report for one CV and up to 10 scored JDs.

    Use the cv_id and jd_id values from parse_cv / parse_jd (the same ones passed to
    save_fit_result). Returns a report_id and the ranking.
    """
    user_id = tool_context.user_id if tool_context else "local"
    store = get_store()
    saved = {r.jd_id: r for r in store.fit_results(user_id, cv_id)}
    found = [saved[j] for j in jd_ids if j in saved]
    missing = [j for j in jd_ids if j not in saved]
    if not found:
        return {"error": "no_results", "why": "save_fit_result for these jobs first"}
    report_id = uuid.uuid4().hex
    store.put_report(user_id, report_id, cv_id, render_report(cv_id, found, missing))
    return {
        "report_id": report_id,
        "ranking": [
            {"jd_id": r.jd_id, "overall": r.overall, "bucket": r.bucket} for r in rank(found)
        ],
        "missing": missing,
    }


def register_report_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            "generate_report", ReportArgs, frozenset({"report:write"}), rate_limit=RateLimit(10, 60)
        )
    )
