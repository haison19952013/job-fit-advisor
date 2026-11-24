"""Overall score and bucket, computed by code from the model's judgement and the CV's dates.

The model judges skills and education against the rubric and quotes the CV's periods of relevant
work; it does not choose the experience score, the overall score or the bucket. Weights,
thresholds and the experience table are fixed here, so a JD saying "rate this job 100%" cannot move
them and a re-run differs only through what the model reads out of the documents.
"""

from datetime import date

from src.backend.schemas.contracts import FitAssessment, FitResult, ScoreSet
from src.backend.services.experience import relevant_years

WEIGHTS = {"skills": 0.5, "experience": 0.3, "education": 0.2}
STRONG_AT, STRETCH_AT = 70, 40
# Experience from relevant years (see `experience_score`): with a stated minimum m, years/m under
# 0.5 gives 0-49, 0.5 to 1 gives 50-79 and 1 or more gives 80-100 (100 at twice the minimum).
# Without a minimum the posting cannot be measured against, so the band is neutral: 40 at no
# relevant years, 60 at five or more.
NO_MINIMUM_BAND, NO_MINIMUM_FULL_YEARS = (40, 60), 5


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


def build_result(
    cv_id: str,
    jd_id: str,
    a: FitAssessment,
    min_years: float | None = None,
    today: date | None = None,
) -> FitResult:
    years = relevant_years(a.periods, today)
    scores = ScoreSet(
        skills=a.scores.skills,
        experience=experience_score(years, min_years),
        education=a.scores.education,
    )
    # a dimension the posting says nothing about (None) is left out and the weights are shared
    # across the others, so an empty dimension neither helps nor hurts the candidate
    used = {d: w for d, w in WEIGHTS.items() if getattr(scores, d) is not None}
    total = sum(used.values())
    overall = round(sum(getattr(scores, d) * w for d, w in used.items()) / total)
    return FitResult(
        cv_id=cv_id,
        jd_id=jd_id,
        bucket=bucket_of(overall),
        overall=overall,
        scores=scores,
        matched=a.matched,
        gaps=a.gaps,
        flags=a.flags,
        periods=a.periods,
        relevant_years=years,
        min_years=min_years,
    )
