"""save_fit_result: the only way a fit score enters the system (plan section 4.2).

Harness step 1 has already validated the shape (scores 0-100, no extra fields). This tool adds the
domain rule: every evidence span must occur verbatim in the stored CV and JD, which it reads from
the store, never from the model. On a violation it returns an error the model can read and fix; it
saves nothing. The overall score and bucket are computed here by code.
"""

from google.adk.tools import ToolContext
from pydantic import BaseModel, ConfigDict, Field

from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import RateLimit, ToolSpec
from src.backend.models.contracts import FitAssessment
from src.backend.security.evidence import validate_evidence
from src.backend.services.fit_scoring import build_result
from src.backend.services.store import get_store


class SaveFitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cv_id: str = Field(pattern=r"^cv:[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")
    jd_id: str = Field(pattern=r"^jd:[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")
    assessment: FitAssessment


def save_fit_result(
    cv_id: str, jd_id: str, assessment: FitAssessment, tool_context: ToolContext | None = None
) -> dict:
    """Save your fit assessment of one CV against one JD.

    cv_id and jd_id are the doc_id values returned by parse_cv and parse_jd. Every matched cv_span
    and jd_span must be copied exactly from those documents. Returns the computed overall score
    and bucket, or a list of problems to fix.
    """
    user_id = tool_context.user_id if tool_context else "local"
    store = get_store()
    cv_text, jd_text = store.get_document(user_id, cv_id), store.get_document(user_id, jd_id)
    if cv_text is None or jd_text is None:
        return {
            "error": "unknown_document",
            "why": "call parse_cv and parse_jd for these ids first",
        }
    problems = validate_evidence(assessment, cv_text, jd_text)
    if problems:
        return {"error": "evidence_invalid", "problems": problems}
    result = build_result(cv_id, jd_id, assessment)
    store.put_fit_result(user_id, result)
    return {"saved": True, "overall": result.overall, "bucket": result.bucket}


def register_fit_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            "save_fit_result", SaveFitArgs, frozenset({"fit:write"}), rate_limit=RateLimit(60, 60)
        )
    )
