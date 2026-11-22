"""ToolSpec: everything the harness needs to know about one tool, declared once."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


@dataclass(frozen=True)
class RateLimit:
    calls: int
    per_seconds: float


def rate_limit(tool: str) -> RateLimit:
    """The tool's limit from settings.json. A tool without an entry cannot be registered."""
    from src.config import settings

    entry = settings.rate_limits.get(tool)
    if entry is None:
        raise KeyError(f"settings.json has no rate_limits entry for the tool {tool!r}")
    return RateLimit(entry.calls, entry.per_seconds)


# (user_id, validated args) -> the exact content an approval covers, or None if it cannot be
# resolved. It is built from server-side data (a stored draft), never from what the model says.
PayloadResolver = Callable[[str, BaseModel], dict | None]

# (validated args, the call) -> a Denial if the content itself is not allowed, else None. Runs in
# step 1 after the schema, for rules a schema cannot state (for example: a note must quote the user).
ContentCheck = Callable[[BaseModel, Any], Any]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    schema: type[BaseModel]  # argument model; must set extra="forbid"
    scopes: frozenset[str]  # every one must be held by the calling agent
    requires_approval: bool = False  # high-risk: also needs the user's approval of `payload`
    rate_limit: RateLimit | None = None  # enforced in step 4
    payload: PayloadResolver | None = None  # what the user approves (required with approval)
    check: ContentCheck | None = None  # extra step-1 rule on the arguments (see ContentCheck)
