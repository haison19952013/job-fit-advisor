"""ToolSpec: everything the harness needs to know about one tool, declared once."""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel


@dataclass(frozen=True)
class RateLimit:
    calls: int
    per_seconds: float


# (user_id, validated args) -> the exact content an approval covers, or None if it cannot be
# resolved. It is built from server-side data (a stored draft), never from what the model says.
PayloadResolver = Callable[[str, BaseModel], dict | None]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    schema: type[BaseModel]  # argument model; must set extra="forbid"
    scopes: frozenset[str]  # every one must be held by the calling agent
    requires_approval: bool = False  # high-risk: also needs the user's approval of `payload`
    rate_limit: RateLimit | None = None  # enforced in step 4
    payload: PayloadResolver | None = None  # what the user approves (required with approval)
