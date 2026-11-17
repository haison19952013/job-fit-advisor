"""ToolSpec: everything the harness needs to know about one tool, declared once."""

from dataclasses import dataclass

from pydantic import BaseModel


@dataclass(frozen=True)
class RateLimit:
    calls: int
    per_seconds: float


@dataclass(frozen=True)
class ToolSpec:
    name: str
    schema: type[BaseModel]  # argument model; must set extra="forbid"
    scopes: frozenset[str]  # every one must be held by the calling agent
    requires_approval: bool = False  # high-risk: also needs a valid approval token
    rate_limit: RateLimit | None = None  # enforced in step 4
