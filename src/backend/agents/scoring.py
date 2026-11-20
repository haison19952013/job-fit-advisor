"""Run the Analyst scoring step on one (CV, JD) pair, through the harness, and return the result.

The result is read back from the store that `save_fit_result` wrote, not parsed from the model's
reply: only a result that passed the evidence check can exist there.
"""

import uuid

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin
from google.adk.runners import InMemoryRunner
from google.genai import types

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.scorer import build_scorer
from src.backend.harness.context import user_context
from src.backend.harness.core import Harness
from src.backend.models.contracts import FitResult
from src.backend.services.store import get_store


class ScoringError(Exception):
    """No valid result was saved (the model gave up, or kept citing text that is not there)."""


async def run_scoring(
    *, harness: Harness, model, user_id: str, api_key: str, cv_file: str, jd_file: str
) -> FitResult:
    cv_id, jd_id = f"cv:{cv_file}", f"jd:{jd_file}"
    get_store().delete_fit_result(user_id, cv_id, jd_id)  # an old score must not pass as this run's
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
