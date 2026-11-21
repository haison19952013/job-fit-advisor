"""Check the Analyst intake agent's reply: it must be valid JSON for the schema, or it is an error."""


class IntakeError(Exception):
    """The model did not produce a valid result (or the harness denied the tool call)."""


def parse_model_output(schema, reply):
    """Validate the Analyst's JSON reply: text (code fences tolerated) or an already-parsed dict,
    which is what a workflow node returns when the reply is JSON. Raises IntakeError."""
    if isinstance(reply, dict):
        try:
            return schema.model_validate(reply)
        except ValueError as e:
            raise IntakeError(f"invalid {schema.__name__}: {str(e)[:200]}") from e
    body = str(reply).strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1].rsplit("```", 1)[0]
    try:
        return schema.model_validate_json(body)
    except ValueError as e:
        raise IntakeError(f"invalid {schema.__name__}: {str(e)[:200]}") from e
