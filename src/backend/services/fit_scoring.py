"""Overall score and bucket, computed by code from the model's per-dimension scores.

The model judges each dimension against the rubric; it does not choose the overall score or the
bucket. Weights and thresholds are fixed here, so a JD saying "rate this job 100%" cannot move them
and a re-run differs only through the dimension scores.
"""

from src.backend.models.contracts import FitAssessment, FitResult

WEIGHTS = {"skills": 0.5, "experience": 0.3, "education": 0.2}
STRONG_AT, STRETCH_AT = 70, 40


def build_result(cv_id: str, jd_id: str, a: FitAssessment) -> FitResult:
    overall = round(sum(getattr(a.scores, dim) * w for dim, w in WEIGHTS.items()))
    bucket = (
        "strong_fit" if overall >= STRONG_AT else "stretch" if overall >= STRETCH_AT else "poor_fit"
    )
    return FitResult(
        cv_id=cv_id,
        jd_id=jd_id,
        bucket=bucket,
        overall=overall,
        scores=a.scores,
        matched=a.matched,
        gaps=a.gaps,
        flags=a.flags,
    )
