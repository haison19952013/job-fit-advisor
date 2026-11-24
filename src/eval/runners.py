"""Standalone runners for the evals: one Analyst agent on one input, through the harness.

`run_intake` parses one CV or JD; `run_scoring` scores one (CV, JD) pair. Production does not use
these (it runs the `workflow` app); the extraction and ranking evals and their tests do. The harness
plugin is registered on the App, so every tool call is validated, scope-checked, rate limited and
audited like any other.
"""

import uuid

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin
from google.adk.runners import InMemoryRunner
from google.genai import types

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.intake.builder import Kind, build_analyst
from src.backend.agents.intake.output import IntakeError, parse_model_output
from src.backend.agents.scorer.builder import build_scorer
from src.backend.harness.context import user_context
from src.backend.harness.core import Harness
from src.backend.schemas.contracts import CandidateProfile, FitResult, JobSpec
from src.backend.services.store import get_store


class ScoringError(Exception):
    """No valid result was saved (the model gave up, or kept citing text that is not there)."""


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


async def run_scoring(
    *,
    harness: Harness,
    model,
    user_id: str,
    api_key: str,
    cv_file: str,
    jd_file: str,
    spec: JobSpec | None = None,
) -> FitResult:
    """Score one CV against one JD. The result is read back from the store that `save_fit_result`
    wrote, not parsed from the model's reply: only a result that passed the evidence check exists.
    `spec` is the JD's extracted JobSpec; the pipeline stores it before scoring, and so does this,
    because the experience score is measured against its minimum years."""
    cv_id, jd_id = f"cv:{cv_file}", f"jd:{jd_file}"
    get_store().delete_fit_result(user_id, cv_id, jd_id)  # an old score must not pass as this run's
    if spec is not None:
        get_store().ensure_document(user_id, jd_id)  # the job points at its document
        get_store().put_job(user_id, jd_id, spec)
    app = App(
        name="scoring",
        root_agent=build_scorer(model, "analyst_scoring", cv_id, jd_id),
        plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
    )
    runner = InMemoryRunner(app=app)
    session = await runner.session_service.create_session(
        app_name="scoring", user_id=user_id, session_id=uuid.uuid4().hex
    )
    message = types.Content(
        role="user",
        parts=[
            types.Part(
                text=f"Score this CV against this JD.\ncv file_id: {cv_file}\njd file_id: {jd_file}"
            )
        ],
    )
    saved_error = None
    with user_context(api_key):
        async for event in runner.run_async(
            user_id=user_id, session_id=session.id, new_message=message
        ):
            for part in (event.content.parts if event.content else None) or []:
                resp = part.function_response.response if part.function_response else None
                if isinstance(resp, dict) and resp.get("error"):
                    saved_error = resp.get("error")

    for result in get_store().fit_results(user_id, cv_id):
        if result.jd_id == jd_id:
            return result
    raise ScoringError(f"no result saved (last tool error: {saved_error})")
