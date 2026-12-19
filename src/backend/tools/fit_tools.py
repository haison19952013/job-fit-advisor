"""The scorer's three tools, in this order: save_fit_result, check_requirements, finalize_scores.

Harness step 1 has already validated the shape (scores 0-100, no extra fields). This tool adds the
domain rule: every evidence span must occur verbatim in the stored CV and JD, which it reads from
the store, never from the model. On a violation it returns an error the model can read and fix; it
saves nothing. The overall score and bucket are computed here by code.

The scorer commits its own scores first (`save_fit_result`), then reads plain-text checks of the CV
against each requirement (`check_requirements`, numbers only, no arguments), then gives its final
skills and education scores (`finalize_scores`). The order is kept in the stored result, not in the
prompt: a save is refused once the checks were shown (so the first scores cannot be rewritten after
seeing them), `finalize_scores` is refused before them and after the first call, and the final
scores move only a little and only the way the checks point (`fit_scoring.revise`). A scorer that
never finalizes leaves its first scores standing.

Which CV and JD a score belongs to is NOT an argument: the pipeline builds one tool per (CV, JD)
pair, so a scorer (or a JD that hijacks it) cannot save a score for another document.
"""

from google.adk.tools import ToolContext
from pydantic import BaseModel, ConfigDict

from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import ToolSpec, rate_limit
from src.backend.schemas.contracts import Checks, FitAssessment, FitResult, Score
from src.backend.security.evidence import validate_evidence
from src.backend.services import signals
from src.backend.services.fit_scoring import MAX_REVISION, apply_final, build_result
from src.backend.services.store import get_store


class SaveFitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment: FitAssessment


class CheckArgs(BaseModel):
    """No arguments: the tool reads the stored CV and posting of its own pair."""

    model_config = ConfigDict(extra="forbid")


class FinalizeArgs(BaseModel):
    """The final section scores. Left out (null) = keep the first score of that section."""

    model_config = ConfigDict(extra="forbid")
    skills: Score | None = None
    education: Score | None = None


def _stored(user_id: str, cv_id: str, jd_id: str) -> FitResult | None:
    found = get_store().fit_results(user_id, cv_id, jd_id)
    return found[0] if found else None


def make_save_fit_result(cv_id: str, jd_id: str):
    """The `save_fit_result` tool for exactly one CV and one JD (doc_ids such as "cv:cv_01.txt")."""

    def save_fit_result(assessment: FitAssessment, tool_context: ToolContext | None = None) -> dict:
        """Save your fit assessment of the CV against the JD you were asked to score.

        Every matched cv_span and jd_span must be copied exactly from the parsed documents.
        Returns the computed overall score and bucket, or a list of problems to fix.
        """
        user_id = tool_context.user_id if tool_context else "local"
        store = get_store()
        earlier = _stored(user_id, cv_id, jd_id)
        if earlier is not None and earlier.checks is not None:
            return {
                "error": "already_checked",
                "why": "the checks were already shown, so the scores cannot be rewritten; "
                "call finalize_scores",
            }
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
        # is each must-have shown in use or only listed: code on the stored texts, never the model
        share = signals.usage_share(job.must_have, cv_text) if job else None
        result = build_result(cv_id, jd_id, assessment, job, usage_share=share)
        store.put_fit_result(user_id, result)
        return {
            "saved": True,
            "overall": result.overall,
            "bucket": result.bucket,
            "next": "call check_requirements, then finalize_scores",
        }

    return save_fit_result


def make_check_requirements(cv_id: str, jd_id: str):
    """The `check_requirements` tool for one CV and one JD. Numbers and short requirement names
    only: no CV or posting text comes back."""

    def check_requirements(tool_context: ToolContext | None = None) -> dict:
        """Show how the CV's text matches each requirement of the posting (keyword and meaning,
        0-100 each), your first scores, and the experience the dated periods gave. Call it once,
        after save_fit_result."""
        user_id = tool_context.user_id if tool_context else "local"
        store = get_store()
        result = _stored(user_id, cv_id, jd_id)
        if result is None:
            return {"error": "no_scores", "why": "call save_fit_result first"}
        if result.checks is None:
            cv_text = store.get_document(user_id, cv_id)
            if cv_text is None:
                return {"error": "unknown_document", "why": "the CV was not read"}
            job = store.get_job(user_id, jd_id)
            embedder = signals.get_embedder()
            must_have = job.must_have if job else []
            skills = signals.requirement_checks(
                must_have, cv_text, embedder, usage=signals.usage_flags(must_have, cv_text)
            )
            education = signals.requirement_checks(
                job.education_required if job else [], cv_text, embedder
            )
            checks = Checks(
                skills=skills,
                education=education,
                skills_signal=signals.section_signal(skills),
                education_signal=signals.section_signal(education),
            )
            result = result.model_copy(update={"checks": checks})
            store.put_fit_result(user_id, result)
        checks, first = result.checks, result.initial
        return {
            "skills": [c.model_dump() for c in checks.skills],
            "skills_signal": checks.skills_signal,
            "education": [c.model_dump() for c in checks.education],
            "education_signal": checks.education_signal,
            "skills_ceiling": result.skills_ceiling,
            "experience": {
                "years": result.relevant_years,
                "minimum": result.min_years,
                "score": result.scores.experience,
            },
            "your_first_scores": {
                "skills": first.skills if first else None,
                "education": first.education if first else None,
            },
            "note": f"matching is by words and by similarity, not by understanding; a final score "
            f"may differ from your first by at most {MAX_REVISION}",
        }

    return check_requirements


def make_finalize_scores(cv_id: str, jd_id: str):
    """The `finalize_scores` tool for one CV and one JD."""

    def finalize_scores(
        skills: int | None = None,
        education: int | None = None,
        tool_context: ToolContext | None = None,
    ) -> dict:
        """Give your final skills and education scores after reading check_requirements. Leave one
        out to keep your first score for it. Call it once."""
        user_id = tool_context.user_id if tool_context else "local"
        result = _stored(user_id, cv_id, jd_id)
        if result is None:
            return {"error": "no_scores", "why": "call save_fit_result first"}
        if result.checks is None:
            return {"error": "not_checked", "why": "call check_requirements first"}
        if result.finalized:
            return {"error": "already_final", "why": "the final scores were given already"}
        done = apply_final(result, result.checks, skills, education)
        get_store().put_fit_result(user_id, done)
        return {
            "saved": True,
            "skills": done.scores.skills,
            "education": done.scores.education,
            "overall": done.overall,
            "bucket": done.bucket,
        }

    return finalize_scores


def register_fit_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            "save_fit_result",
            SaveFitArgs,
            frozenset({"fit:write"}),
            rate_limit=rate_limit("save_fit_result"),
        )
    )
    registry.register(
        ToolSpec(
            "check_requirements",
            CheckArgs,
            frozenset({"fit:write"}),
            rate_limit=rate_limit("check_requirements"),
        )
    )
    registry.register(
        ToolSpec(
            "finalize_scores",
            FinalizeArgs,
            frozenset({"fit:write"}),
            rate_limit=rate_limit("finalize_scores"),
        )
    )
