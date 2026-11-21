"""Two dummy tools that exercise the harness end to end (replaced by the real tools in Sprint 2+).

`echo` is harmless; `send_application_email` is high-risk, so it needs the `email:send` scope
(the Analyst does not hold it) and an approval token.
"""

from pydantic import BaseModel, ConfigDict, Field

from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import RateLimit, ToolSpec


class EchoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=200)


class SendEmailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str = Field(max_length=64)


def echo(text: str) -> dict:
    """Echo text back."""
    return {"echoed": text}


def send_application_email(draft_id: str) -> dict:
    """Send a drafted application email (high-risk: scope and approval required)."""
    return {"sent": draft_id}


def register_demo_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec("echo", EchoArgs, frozenset({"jd:read"}), rate_limit=RateLimit(60, 60))
    )
    registry.register(
        ToolSpec(
            "send_application_email",
            SendEmailArgs,
            frozenset({"email:send"}),
            requires_approval=True,
            rate_limit=RateLimit(10, 3600),
        )
    )
