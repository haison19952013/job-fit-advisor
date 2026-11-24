"""Evidence-span validator (plan section 3, scoring): every claim must point at real text.

A match (and a period of experience) is only accepted if its CV span occurs verbatim in the stored CV and its JD span occurs
verbatim in the stored JD (whitespace differences ignored, case respected). A gap's requirement must
occur in the JD (case ignored, since models capitalise names differently). A dimension scored above
zero needs at least one match for it. This is what stops invented skills and score-stuffing text
planted in a document: the model cannot score on something the document does not say.
"""

import re
import unicodedata

from src.backend.schemas.contracts import Dimension, FitAssessment

# experience has no match requirement: its evidence is the quoted periods, checked below
_DIMENSIONS: tuple[Dimension, ...] = ("skills", "education")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()


MIN_SPAN_WORDS, MIN_SPAN_CHARS = 2, 8


def _is_meaningful(span: str) -> bool:
    return len(span.split()) >= MIN_SPAN_WORDS and len(span) >= MIN_SPAN_CHARS


def validate_evidence(assessment: FitAssessment, cv_text: str, jd_text: str) -> list[dict]:
    """Return a list of problems (empty means the evidence is valid). Never echoes document text."""
    cv, jd = _norm(cv_text), _norm(jd_text)
    jd_lower = jd.lower()
    problems: list[dict] = []
    for i, m in enumerate(assessment.matched):
        for field, text in (("cv_span", cv), ("jd_span", jd)):
            span = _norm(getattr(m, field))
            if not _is_meaningful(span):
                # "and" or "the" occurs in every document: it proves nothing
                problems.append({"match": i, "field": field, "why": "too short to be evidence"})
            elif span not in text:
                problems.append(
                    {
                        "match": i,
                        "field": field,
                        "why": f"not found verbatim in the {field[:2].upper()}",
                    }
                )
    for i, period in enumerate(assessment.periods):
        span = _norm(period.cv_span)
        if not _is_meaningful(span):
            problems.append({"period": i, "field": "cv_span", "why": "too short to be evidence"})
        elif span not in cv:
            problems.append(
                {"period": i, "field": "cv_span", "why": "not found verbatim in the CV"}
            )
        if period.end != "present" and period.end < period.start:  # YYYY-MM sorts as text
            problems.append({"period": i, "field": "end", "why": "ends before it starts"})
    for i, g in enumerate(assessment.gaps):
        if _norm(g.requirement).lower() not in jd_lower:
            problems.append({"gap": i, "field": "requirement", "why": "not found in the JD"})
    covered = {m.dimension for m in assessment.matched}
    for dim in _DIMENSIONS:
        score = getattr(assessment.scores, dim)
        if score is not None and score > 0 and dim not in covered:
            problems.append({"dimension": dim, "why": "scored above 0 with no evidence match"})
    return problems
