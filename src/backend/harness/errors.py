"""What the harness returns when it refuses a call. The agent sees `to_dict()`, not a traceback."""

from dataclasses import dataclass
from enum import StrEnum


class Step(StrEnum):
    VALIDATE = "validate"
    AUTH = "auth"
    SCOPES = "scopes"
    RATE_LIMIT = "rate_limit"
    AUDIT = "audit"
    EXECUTE = "execute"


@dataclass(frozen=True)
class Denial:
    step: Step
    code: str  # short machine-readable reason, e.g. "missing_scope", "bad_token"
    message: str  # safe to show to the agent: never contains secrets or submitted values

    def to_dict(self) -> dict:
        return {
            "error": "denied_by_harness",
            "step": str(self.step),
            "code": self.code,
            "message": self.message,
        }
