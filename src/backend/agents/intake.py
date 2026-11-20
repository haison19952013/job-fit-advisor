"""Run the Analyst intake on one document, through the harness, and return the structured result.

Used by the extraction eval and (from Sprint 3) the pipeline. The harness plugin is registered on
the App, so the parse call is validated, scope-checked, rate limited and audited like any other.
"""

import uuid

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin
from google.adk.runners import InMemoryRunner
from google.genai import types

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.analyst import Kind, build_analyst
from src.backend.harness.context import user_context
from src.backend.harness.core import Harness
from src.backend.models.contracts import CandidateProfile, JobSpec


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


async def run_intake(
    kind: Kind,
    *,
    harness: Harness,
    model,
    user_id: str,
    api_key: str,
    file_id: str | None = None,
    text: str | None = None,
) -> CandidateProfile | JobSpec:
    """Parse one CV or JD with the Analyst. Give exactly one of file_id or text."""
    if (file_id is None) == (text is None):
        raise ValueError("give exactly one of file_id or text")
    schema = CandidateProfile if kind == "cv" else JobSpec
    app = App(
        name="intake",
        root_agent=build_analyst(kind, model, name="analyst_intake"),
        plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
    )
    runner = InMemoryRunner(app=app)
    session = await runner.session_service.create_session(
        app_name="intake", user_id=user_id, session_id=uuid.uuid4().hex
    )
    request = f"file_id: {file_id}" if file_id else f"pasted text:\n{text}"
    message = types.Content(role="user", parts=[types.Part(text=f"Parse this {kind}. {request}")])

    final_text, flagged, tool_error, parsed = "", False, None, False
    with user_context(api_key):
        async for event in runner.run_async(
            user_id=user_id, session_id=session.id, new_message=message
        ):
            for part in (event.content.parts if event.content else None) or []:
                resp = part.function_response.response if part.function_response else None
                if isinstance(resp, dict):
                    flagged = flagged or bool(resp.get("suspicious"))
                    tool_error = tool_error or resp.get("error")
                    parsed = parsed or ("text" in resp and "error" not in resp)
            if event.is_final_response() and event.content and event.content.parts:
                final_text = event.content.parts[0].text or ""

    if not parsed:  # a denied or failed parse leaves nothing to extract; any answer is invented
        raise IntakeError(f"the document was not read (tool error: {tool_error})")
    if not final_text:
        raise IntakeError(f"no answer from the model (tool error: {tool_error})")
    result = parse_model_output(schema, final_text)
    # The flag comes from the parse tool's own checks, never from what the model wrote.
    return result.model_copy(update={"suspicious_content": flagged})
