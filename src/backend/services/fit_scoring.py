"""Overall score and bucket, computed by code from the model's judgement and the CV's dates.

The model judges skills and education against the rubric and quotes the CV's periods of relevant
work; it does not choose the experience score, the overall score or the bucket. Weights,
thresholds and the experience table are fixed here, so a JD saying "rate this job 100%" cannot move
them and a re-run differs only through what the model reads out of the documents.
"""

import re
from datetime import date

from src.backend.schemas.contracts import (
    Checks,
    FitAssessment,
    FitResult,
    Gap,
    InitialScores,
    JobSpec,
    ScoreSet,
)
from src.backend.services.experience import relevant_years

WEIGHTS = {"skills": 0.5, "experience": 0.3, "education": 0.2}
STRONG_AT, STRETCH_AT = 70, 40
# Experience from relevant years (see `experience_score`): with a stated minimum m, years/m under
# 0.5 gives 0-49, 0.5 to 1 gives 50-79 and 1 or more gives 80-100 (100 at twice the minimum).
# Without a minimum the posting cannot be measured against, so the band is neutral: 40 at no
# relevant years, 60 at five or more.
NO_MINIMUM_BAND, NO_MINIMUM_FULL_YEARS = (40, 60), 5
# A posting can call a requirement its core ("the heart of this role"). If the CV has a gap there,
# meeting the minor requirements cannot lift the skills score above this.
CORE_MISSING_SKILLS_CAP = 60
# ... and the job cannot read as a strong fit: its bucket is at most "stretch".
# When none of the posting's must-haves is shown in use anywhere in the CV (every one only appears in a
# skills list, see signals.usage_flags), skills cannot rise above this: a list of the posting's own
# words must not carry a CV that shows none of them at work. 35 is the rubric's "a few" band.
USAGE_CEILING = 35


# After the scorer has seen the text checks (`check_requirements`) it gives final skills and
# education scores. Code keeps the revision small and in the direction the checks point.
MAX_REVISION = 15
# A final score this far from its section's text check is flagged `scorers_disagree`.
DISAGREE_AT = 40


def revise(initial: int | None, final: int | None, signal: int | None) -> int | None:
    """The applied final score of a section. A section the posting says nothing about (None) stays
    None; no final given, or no text check for the section (the posting lists no requirement),
    keeps the first score. The move is at most MAX_REVISION, and a score can go up only when the
    text check is at least as high as the first score, down only when it is at most as high, so a
    model cannot be talked into a number the checks do not support."""
    if initial is None:
        return None
    if final is None or signal is None:
        return initial
    final = min(initial + MAX_REVISION, max(initial - MAX_REVISION, final))
    if (final > initial and signal < initial) or (final < initial and signal > initial):
        return initial
    return final


def skills_ceiling(usage_share: float | None) -> int | None:
    return USAGE_CEILING if usage_share == 0 else None


def bucket_of(overall: int) -> str:
    return (
        "strong_fit" if overall >= STRONG_AT else "stretch" if overall >= STRETCH_AT else "poor_fit"
    )


def experience_score(years: float, minimum: float | None) -> int:
    if not minimum:
        low, high = NO_MINIMUM_BAND
        return round(low + (high - low) * min(years, NO_MINIMUM_FULL_YEARS) / NO_MINIMUM_FULL_YEARS)
    ratio = years / minimum
    if ratio < 0.5:
        return round(98 * ratio)
    if ratio < 1:
        return round(50 + 58 * (ratio - 0.5))
    return round(80 + 20 * min(ratio - 1, 1))


def _name(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def missing_core(job: JobSpec | None, gaps: list[Gap]) -> list[str]:
    """The posting's core requirements that the assessment lists as gaps (same name, or one name
    inside the other: "PyTorch" and "PyTorch 2")."""
    names = [_name(g.requirement) for g in gaps]
    return [
        c
        for c in (job.core if job else [])
        if any(_name(c) == n or (len(n) >= 3 and (n in _name(c) or _name(c) in n)) for n in names)
    ]


def lowest_minimum(job: JobSpec | None) -> float | None:
    if job is None:
        return None
    return min((lv.min_years for lv in job.levels), default=job.min_years)


def overall_and_bucket(scores: ScoreSet, core_missing: bool) -> tuple[int, str]:
    # a dimension the posting says nothing about (None) is left out and the weights are shared
    # across the others, so an empty dimension neither helps nor hurts the candidate
    used = {d: w for d, w in WEIGHTS.items() if getattr(scores, d) is not None}
    total = sum(used.values())
    overall = round(sum(getattr(scores, d) * w for d, w in used.items()) / total)
    bucket = bucket_of(overall)
    if core_missing and bucket == "strong_fit":
        bucket = "stretch"  # an essential requirement is missing, whatever the average says
    return overall, bucket


def apply_final(
    result: FitResult, checks: Checks, skills: int | None, education: int | None
) -> FitResult:
    """The result with the scorer's final skills and education scores applied (see `revise`).
    Experience is not revisable: it stays what the dated periods gave."""
    final = ScoreSet(
        skills=revise(result.scores.skills, skills, checks.skills_signal),
        experience=result.scores.experience,
        education=revise(result.scores.education, education, checks.education_signal),
    )
    if result.core_missing and final.skills is not None:
        final.skills = min(final.skills, CORE_MISSING_SKILLS_CAP)
    if result.skills_ceiling is not None and final.skills is not None:
        final.skills = min(final.skills, result.skills_ceiling)
    overall, bucket = overall_and_bucket(final, bool(result.core_missing))
    flags = list(result.flags)
    sections = ((final.skills, checks.skills_signal), (final.education, checks.education_signal))
    far = any(
        score is not None and signal is not None and abs(score - signal) > DISAGREE_AT
        for score, signal in sections
    )
    if far and "scorers_disagree" not in flags:
        flags.append("scorers_disagree")
    return result.model_copy(
        update={
            "scores": final,
            "overall": overall,
            "bucket": bucket,
            "flags": flags,
            "checks": checks,
            "finalized": True,
        }
    )


def build_result(
    cv_id: str,
    jd_id: str,
    a: FitAssessment,
    job: JobSpec | None = None,
    today: date | None = None,
    usage_share: float | None = None,
) -> FitResult:
    """`job` is the posting's stored JobSpec: its lowest minimum years measures the experience, and
    a core requirement the assessment lists as a gap caps the skills score. The result keeps these
    first scores as `initial`; `apply_final` changes them after the scorer has seen the checks."""
    years = relevant_years(a.periods, today)
    minimum = lowest_minimum(job)
    core_missing = missing_core(job, a.gaps)
    skills = a.scores.skills
    if core_missing and skills is not None:
        skills = min(skills, CORE_MISSING_SKILLS_CAP)
    ceiling = skills_ceiling(usage_share)
    flags = list(a.flags)
    if ceiling is not None and skills is not None and skills > ceiling:
        skills = ceiling
        flags.append("listed_not_used")
    scores = ScoreSet(
        skills=skills,
        experience=experience_score(years, minimum),
        education=a.scores.education,
    )
    overall, bucket = overall_and_bucket(scores, bool(core_missing))
    return FitResult(
        cv_id=cv_id,
        jd_id=jd_id,
        bucket=bucket,
        overall=overall,
        initial=InitialScores(
            skills=scores.skills,
            education=scores.education,
            overall=overall,
            skills_as_given=a.scores.skills,
        ),
        scores=scores,
        matched=a.matched,
        gaps=a.gaps,
        flags=flags,
        used_share=usage_share,
        skills_ceiling=ceiling,
        periods=a.periods,
        relevant_years=years,
        min_years=minimum,
        levels=job.levels if job else [],
        core_missing=core_missing,
    )
