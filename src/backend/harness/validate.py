"""Step 1: validate the arguments against the tool's Pydantic schema."""

from pydantic import BaseModel, ValidationError

from .errors import Denial, Step
from .spec import ToolSpec


def validate(spec: ToolSpec, args: dict) -> BaseModel | Denial:
    try:
        return spec.schema.model_validate(args)
    except ValidationError as e:
        # include_input=False: never echo submitted values back (they may be sensitive/injected)
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in e.errors(include_input=False, include_url=False)
        )
        return Denial(Step.VALIDATE, "invalid_arguments", f"{spec.name}: {problems}")
