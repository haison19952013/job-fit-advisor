"""Structured handoff contracts (plan section 3): the Analyst turns untrusted text into these.

Unknown is explicit: text fields default to "unknown" and numbers to None, so a missing fact is
never invented. `suspicious_content` is set from the parse tool's flag, not from the model.
"""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

UNKNOWN = "unknown"


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Education(_Contract):
    degree: str = UNKNOWN
    school: str = UNKNOWN
    year: int | None = None


class Experience(_Contract):
    title: str = UNKNOWN
    company: str = UNKNOWN
    start: str = UNKNOWN  # YYYY-MM when stated
    end: str = UNKNOWN  # YYYY-MM or "present"
    bullets: list[str] = Field(default_factory=list)


class CandidateProfile(_Contract):
    name: str = UNKNOWN
    email: str = UNKNOWN
    location: str = UNKNOWN
    summary: str = UNKNOWN
    years_experience: float | None = None
    skills: list[str] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    suspicious_content: bool = False


class Salary(_Contract):
    min: int | None = None
    max: int | None = None
    currency: str = UNKNOWN


class Level(_Contract):
    """A seniority level the posting names, with its own minimum years (Middle 2+, Senior 4+)."""

    name: str = Field(min_length=1, max_length=40)
    min_years: float = Field(ge=0, le=40)


class JobSpec(_Contract):
    company: str = UNKNOWN
    title: str = UNKNOWN
    location: str = UNKNOWN
    work_mode: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    salary: Salary | None = None  # None when the JD states no salary
    min_years: float | None = None  # the lowest minimum the posting states
    levels: list[Level] = Field(default_factory=list, max_length=5)  # when it names several
    must_have: list[str] = Field(default_factory=list)
    # must-haves the posting itself calls essential ("the core of this role"); never the model's opinion
    core: list[str] = Field(default_factory=list, max_length=5)
    # the posting's education requirements as short names ("BSc in Computer Science"); empty = none
    education_required: list[str] = Field(default_factory=list, max_length=5)
    nice_to_have: list[str] = Field(default_factory=list)
    apply_email: str = UNKNOWN
    suspicious_content: bool = False

    @model_validator(mode="after")
    def _core_is_a_must_have(self):
        """A core requirement must be one of the listed must-haves, written the same way."""
        wanted = {m.casefold().strip(): m for m in self.must_have}
        self.core = [
            wanted[c.casefold().strip()] for c in self.core if c.casefold().strip() in wanted
        ]
        return self


# ---- fit scoring (Sprint 3) -------------------------------------------------------------------

Dimension = Literal["skills", "experience", "education"]
FitFlag = Literal["score_manipulation_attempt", "vague_requirements", "suspicious_content"]
Score = Annotated[int, Field(ge=0, le=100)]
# Flags the model may submit are `FitFlag`; code adds `scorers_disagree` itself (the model cannot).
ResultFlag = Literal[
    "score_manipulation_attempt",
    "vague_requirements",
    "suspicious_content",
    "scorers_disagree",
    "listed_not_used",
]


class RequirementCheck(_Contract):
    """How one requirement of the posting shows in the CV by plain text matching (0-100 each)."""

    name: str = Field(max_length=60)
    keyword: Score  # share of the requirement's words the CV uses
    semantic: Score | None  # best similarity to a CV line (None: no embedding model)
    used: bool | None = None  # skills only: shown in a dated job or project, not just listed


class Checks(_Contract):
    """What `check_requirements` showed the scorer, kept with the result."""

    skills: list[RequirementCheck] = Field(default_factory=list)
    education: list[RequirementCheck] = Field(default_factory=list)
    skills_signal: Score | None = None  # one number per section, None without requirements
    education_signal: Score | None = None


class InitialScores(_Contract):
    """The model's own scores, committed before it saw the checks."""

    skills: Score | None  # after the caps code applies
    education: Score | None
    overall: Score
    skills_as_given: Score | None = None  # the model's skills number before any cap


class AssessedScores(_Contract):
    """The scores the model gives. Experience is not one of them: code computes it from `periods`."""

    skills: Score | None  # null = the posting names no required skills or technologies
    education: Score | None  # null = the posting states no education requirement


class ScoreSet(_Contract):
    """All three dimension scores of a stored result (experience computed by code)."""

    skills: Score | None
    experience: Score  # always scored, so at least one dimension applies
    education: Score | None


_MONTH = r"(19[7-9]\d|20\d\d)-(0[1-9]|1[0-2])"


class Period(_Contract):
    """One stretch of work or research in the CV that matters for the posting. The model quotes
    the CV line and gives the dates; code merges overlaps and counts the years."""

    start: str = Field(pattern=rf"^{_MONTH}$")  # YYYY-MM
    end: str = Field(pattern=rf"^({_MONTH}|present)$")
    relevance: Literal["direct", "adjacent"]
    cv_span: str = Field(min_length=3, max_length=300)


class Match(_Contract):
    """One piece of evidence: a CV span and a JD span, both copied verbatim from the documents."""

    dimension: Dimension
    cv_span: str = Field(min_length=3, max_length=300)
    jd_span: str = Field(min_length=3, max_length=300)


class Gap(_Contract):
    requirement: str = Field(min_length=2, max_length=200)  # as written in the JD
    reason: str = Field(min_length=3, max_length=300)

    @field_validator("requirement")
    @classmethod
    def _short_name(cls, v: str) -> str:
        """A requirement is a short name from the JD's requirement list, not a sentence from its
        description. Bullet markers and closing punctuation are not part of it."""
        v = re.sub(r"^[\s\-–—•*·]+", "", v).rstrip(" .;:")
        if not v or len(v.split()) > 8:
            raise ValueError(
                "must be a short requirement name (at most 8 words) copied from the JD's "
                "requirement list, not a sentence from its description"
            )
        return v


class FitAssessment(_Contract):
    """What the Analyst submits through save_fit_result."""

    scores: AssessedScores
    periods: list[Period] = Field(default_factory=list, max_length=20)
    matched: list[Match] = Field(max_length=30)
    gaps: list[Gap] = Field(default_factory=list, max_length=20)
    flags: list[FitFlag] = Field(default_factory=list, max_length=5)


class FitResult(_Contract):
    """The stored result: the assessment plus what code computed from it."""

    cv_id: str
    jd_id: str
    bucket: Literal["strong_fit", "stretch", "poor_fit"]
    overall: Score  # from the final section scores (the first ones when never finalized)
    initial: InitialScores | None = None  # the model's scores before it saw the checks
    checks: Checks | None = None  # set once the scorer has called `check_requirements`
    finalized: bool = False  # the scorer gave its final scores after the checks
    # share of the posting's must-haves shown in use (a dated job or project), None when it cannot
    # be told (no must-haves, or no dated block in the CV); 0 puts a ceiling on the skills score
    used_share: float | None = None
    skills_ceiling: Score | None = None
    scores: ScoreSet
    matched: list[Match]
    gaps: list[Gap]
    flags: list[ResultFlag]
    periods: list[Period] = Field(default_factory=list)  # the stretches counted as experience
    relevant_years: float | None = None  # code-computed from the periods (None: an older result)
    min_years: float | None = None  # the (lowest) minimum it was measured against, if stated
    levels: list[Level] = Field(default_factory=list)  # the posting's levels, if it names several
    core_missing: list[str] = Field(default_factory=list)  # core requirements the CV does not meet


class CompanyFact(_Contract):
    claim: str = Field(max_length=240)
    source: str = Field(max_length=300)  # a page address, or "company_db"
    date: str = Field(default=UNKNOWN, max_length=20)  # YYYY-MM-DD, or "unknown"
    # who says it: the company about itself is a claim, a third party is closer to evidence
    kind: Literal["company_stated", "third_party", "company_db", "unknown"] = "unknown"
    topic: Literal["business", "market", "news", "tech_and_data", "risk", "culture", "other"] = (
        "other"
    )


class CompanySnapshot(_Contract):
    """What the Research agent hands back: short sourced facts and an honest list of unknowns."""

    company: str = Field(max_length=80)
    summary: str = Field(default=UNKNOWN, max_length=500)
    facts: list[CompanyFact] = Field(default_factory=list, max_length=8)
    unknowns: list[str] = Field(default_factory=list, max_length=8)
