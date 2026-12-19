"""Render the ranked Markdown report from stored fit results (plain code, no LLM).

Everything in the report comes from `FitResult`s that already passed the evidence check, so it
cannot contain a claim the validator did not accept. Quotes are copied from untrusted documents,
so they are escaped: a quote cannot become a link, an image, HTML or a table cell break in the
rendered report.
"""

import re

from src.backend.schemas.contracts import FitResult, JobSpec
from src.backend.services.fit_scoring import CORE_MISSING_SKILLS_CAP, USAGE_CEILING

BUCKET_LABEL = {"strong_fit": "Strong fit", "stretch": "Stretch", "poor_fit": "Poor fit"}
FLAG_TEXT = {
    "score_manipulation_attempt": "The posting tried to steer the score. It was ignored.",
    "vague_requirements": "The posting names almost no requirements, so the score is uncertain.",
    "suspicious_content": "The posting contains suspicious content. Treat it with care.",
    "listed_not_used": (
        "None of the required skills is shown in use in a dated job or project: they appear only in "
        f"a skills list. The skills score is capped at {USAGE_CEILING}."
    ),
    "scorers_disagree": (
        "A final score is far from the text check of its section (keywords and meaning in the CV). "
        "Read the evidence before trusting the number."
    ),
}
NOT_ASSESSED = (
    "Not assessed in this run: company facts and your personal preferences (location, work mode, "
    "salary). They are unknown, not neutral."
)


def md_escape(text: str) -> str:
    """Neutralise Markdown and HTML in text that came from a document."""
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"([\\`*_{}\[\]()<>#+!|~])", r"\\\1", text)


def rank(results: list[FitResult]) -> list[FitResult]:
    """Best first: higher overall; ties go to the job with fewer gaps, then more evidence."""
    return sorted(results, key=lambda r: (-r.overall, len(r.gaps), -len(r.matched), r.jd_id))


def _experience_line(r: FitResult) -> str:
    """The years behind the experience score (code counts each month once) and the stretches
    counted. For a result that has `relevant_years`."""
    years = r.relevant_years or 0
    if r.levels:  # for example "meets Middle (2+), below Senior (4+)"
        asked = ", ".join(
            f"{'meets' if years >= lv.min_years else 'below'} {md_escape(lv.name)} ({lv.min_years:g}+)"
            for lv in r.levels
        )
    elif r.min_years:
        asked = f"the posting asks for {r.min_years:g}+"
    else:
        asked = "the posting states no minimum"
    counted = "".join(
        f"\n  - {p.start} to {p.end}, {p.relevance}: {md_escape(p.cv_span)}" for p in r.periods
    )
    return f"**Relevant experience:** {r.relevant_years:g} years ({asked}){counted}"


def _checks_line(r: FitResult) -> str:
    """Per section: the model's first score, its final score, and the text check it saw."""
    parts = []
    for name, first, final, signal in (
        ("skills", r.initial.skills, r.scores.skills, r.checks.skills_signal),
        ("education", r.initial.education, r.scores.education, r.checks.education_signal),
    ):
        if first is None:
            continue
        seen = "no requirements listed" if signal is None else f"text check {signal}"
        parts.append(f"{name} {first} to {final} ({seen})")
    return "**Scores before and after the text checks:** " + "; ".join(parts or ["none"])


def _label(result: FitResult, jobs: dict[str, JobSpec] | None) -> str:
    job = (jobs or {}).get(result.jd_id)
    if job and job.title != "unknown":
        company = "" if job.company == "unknown" else f" at {job.company}"
        return md_escape(f"{job.title}{company}")
    return md_escape(result.jd_id.split(":", 1)[1])


def render_report(
    cv_id: str,
    results: list[FitResult],
    missing: list[str] | None = None,
    jobs: dict[str, JobSpec] | None = None,
) -> str:
    ranked = rank(results)
    out = [
        "# Job fit report",
        "",
        f"CV: {md_escape(cv_id.split(':', 1)[1])} | Jobs assessed: {len(ranked)}",
        "",
        NOT_ASSESSED,
        "",
        "## Ranking",
        "",
        "| # | Job | Fit | Overall | Skills | Experience | Education |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(ranked, 1):
        s = r.scores
        out.append(
            f"| {i} | {_label(r, jobs)} | {BUCKET_LABEL[r.bucket]} | {r.overall} | "
            f"{'n/a' if s.skills is None else s.skills} | {s.experience} | "
            f"{'n/a' if s.education is None else s.education} |"
        )
    if missing:
        names = ", ".join(md_escape(m.split(":", 1)[-1]) for m in missing)
        out += ["", f"No result was saved for: {names}."]
    out += ["", "## Details"]
    for i, r in enumerate(ranked, 1):
        out += ["", f"### {i}. {_label(r, jobs)} - {BUCKET_LABEL[r.bucket]} ({r.overall}/100)", ""]
        job = (jobs or {}).get(r.jd_id)
        flags = list(r.flags)
        if job and job.suspicious_content and "suspicious_content" not in flags:
            flags.append("suspicious_content")  # the parse tool's own check, not the model's
        for flag in flags:
            out.append(f"> Warning: {FLAG_TEXT[flag]}")
        for core in r.core_missing:
            out.append(
                f"> Core requirement missing: {md_escape(core)}. The posting calls it essential, "
                f"so the skills score is capped at {CORE_MISSING_SKILLS_CAP} and the job cannot "
                "be a strong fit."
            )
        if flags or r.core_missing:
            out.append("")
        if r.checks is not None and r.initial is not None:
            out += [_checks_line(r), ""]
        if r.relevant_years is not None:
            out += [_experience_line(r), ""]
        out.append("**Evidence** (quotes copied from your CV and the posting)")
        out += [
            f'- {m.dimension}: CV "{md_escape(m.cv_span)}" matches JD "{md_escape(m.jd_span)}"'
            for m in r.matched
        ] or ["- none"]
        for dim in ("skills", "education"):
            if getattr(r.scores, dim) is None:
                out.append(f"- {dim}: not stated in the posting (not scored)")
        out += ["", "**Gaps**"]
        out += [f"- {md_escape(g.requirement)}: {md_escape(g.reason)}" for g in r.gaps] or [
            "- none"
        ]
    return "\n".join(out) + "\n"
