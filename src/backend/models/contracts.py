"""Structured handoff contracts (plan section 3): the Analyst turns untrusted text into these.

Unknown is explicit: text fields default to "unknown" and numbers to None, so a missing fact is
never invented. `suspicious_content` is set from the parse tool's flag, not from the model.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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


class JobSpec(_Contract):
    company: str = UNKNOWN
    title: str = UNKNOWN
    location: str = UNKNOWN
    work_mode: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    salary: Salary | None = None  # None when the JD states no salary
    min_years: float | None = None
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    apply_email: str = UNKNOWN
    suspicious_content: bool = False
