"""save_fit_result: the only way a fit score enters the system (plan section 4.2).

Harness step 1 has already validated the shape (scores 0-100, no extra fields). This tool adds the
domain rule: every evidence span must occur verbatim in the stored CV and JD, which it reads from
the store, never from the model. On a violation it returns an error the model can read and fix; it
saves nothing. The overall score and bucket are computed here by code.

Which CV and JD a score belongs to is NOT an argument: the pipeline builds one tool per (CV, JD)
pair, so a scorer (or a JD that hijacks it) cannot save a score for another document.
"""

from google.adk.tools import ToolContext
from pydantic import BaseModel, ConfigDict

from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import ToolSpec, rate_limit
from src.backend.schemas.contracts import FitAssessment
from src.backend.security.evidence import validate_evidence
from src.backend.services.fit_scoring import build_result
from src.backend.services.store import get_store


class SaveFitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment: FitAssessment


def make_save_fit_result(cv_id: str, jd_id: str):
    """The `save_fit_result` tool for exactly one CV and one JD (doc_ids such as "cv:cv_01.txt")."""

    def save_fit_result(assessment: FitAssessment, tool_context: ToolContext | None = None) -> dict:
        """Save your fit assessment of the CV against the JD you were asked to score.

        Every matched cv_span and jd_span must be copied exactly from the parsed documents.
        Returns the computed overall score and bucket, or a list of problems to fix.
        """
        user_id = tool_context.user_id if tool_context else "local"
        store = get_store()
        cv_text, jd_text = store.get_document(user_id, cv_id), store.get_document(user_id, jd_id)
        if cv_text is None or jd_text is None:
            return {
                "error": "unknown_document",
                "why": "call parse_cv and parse_jd for the file ids in the request first",
            }
        problems = validate_evidence(assessment, cv_text, jd_text)
        if problems:
            return {"error": "evidence_invalid", "problems": problems}
        # The posting's minimum comes from the stored JobSpec (the pipeline's own intake), never
        # from the model: a JD cannot make the model name a lower one.
        job = store.get_job(user_id, jd_id)
        result = build_result(cv_id, jd_id, assessment, job.min_years if job else None)
        store.put_fit_result(user_id, result)
        return {"saved": True, "overall": result.overall, "bucket": result.bucket}

    return save_fit_result


def register_fit_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            "save_fit_result",
            SaveFitArgs,
            frozenset({"fit:write"}),
            rate_limit=rate_limit("save_fit_result"),
        )
    )
