"""The pipeline: the root of the job-fit app, deterministic code with no LLM of its own (plan section 3).

It runs the fixed steps in a fixed order: for each JD, intake (JobSpec) and scoring, then one
report. The Analyst does the reading and judging; this code decides what runs, how many JDs are
accepted, what happens when one fails, and where results go. Each step runs in its own isolated
runner (own session, same harness plugin), so one JD's text never leaks into another JD's
conversation and every tool call is still validated, scoped, rate limited and audited.

Input is session state: `cv_file` and `jd_files` (file ids from POST /files, or sample file names).
Output is a final event with the report id; the Markdown is fetched from GET /reports/{id}.
"""

import asyncio
import uuid
from collections.abc import AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types

from src.backend.agents.intake import IntakeError, run_intake
from src.backend.agents.scoring import ScoringError, run_scoring
from src.backend.harness.context import current_user_key
from src.backend.harness.core import Harness
from src.backend.models.contracts import JobSpec
from src.backend.services.report import render_report
from src.backend.services.store import get_store
from src.config import settings

MAX_JDS = 10
CONCURRENCY = 3


def get_model():
    """The model for every Analyst step. A function so tests can swap it."""
    return settings.build_llm()


class JobFitPipeline(BaseAgent):
    harness: Harness

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        cv_file, jd_files = state.get("cv_file"), state.get("jd_files")
        problem = _check_input(cv_file, jd_files)
        if problem:
            yield self._say(ctx, f"error: {problem}")
            return

        user_id, api_key = ctx.session.user_id, current_user_key.get() or ""
        model, limit = get_model(), asyncio.Semaphore(CONCURRENCY)
        common = {"harness": self.harness, "model": model, "user_id": user_id, "api_key": api_key}

        async def one(jd_file: str):
            async with limit:
                try:
                    spec, _ = await asyncio.gather(
                        run_intake("jd", file_id=jd_file, **common),
                        run_scoring(cv_file=cv_file, jd_file=jd_file, **common),
                    )
                    return jd_file, spec, None
                except (IntakeError, ScoringError) as e:
                    return jd_file, None, str(e)[:120]  # one bad JD does not stop the others

        outcomes = await asyncio.gather(*[one(j) for j in jd_files])
        failed = {jd: why for jd, spec, why in outcomes if why}
        jobs: dict[str, JobSpec] = {f"jd:{jd}": spec for jd, spec, why in outcomes if spec}

        cv_id, store = f"cv:{cv_file}", get_store()
        saved = {r.jd_id: r for r in store.fit_results(user_id, cv_id)}
        wanted = [f"jd:{j}" for j in jd_files]
        results = [saved[j] for j in wanted if j in saved]
        if not results:
            yield self._say(ctx, f"error: no job could be scored ({failed})")
            return
        missing = [j for j in wanted if j not in saved]
        report_id = uuid.uuid4().hex
        store.put_report(user_id, report_id, cv_id, render_report(cv_id, results, missing, jobs))
        note = f" failed: {sorted(failed)}" if failed else ""
        yield self._say(ctx, f"report_id: {report_id}{note}", {"report_id": report_id})

    def _say(self, ctx: InvocationContext, text: str, state_delta: dict | None = None) -> Event:
        return Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            content=types.Content(role="model", parts=[types.Part(text=text)]),
            actions=EventActions(state_delta=state_delta or {}),
        )


def _check_input(cv_file, jd_files) -> str | None:
    if not isinstance(cv_file, str) or not cv_file:
        return "session state needs cv_file (a file id)"
    if not isinstance(jd_files, list) or not jd_files:
        return "session state needs jd_files (a non-empty list of file ids)"
    if len(jd_files) > MAX_JDS:
        return f"at most {MAX_JDS} job descriptions per request"
    if not all(isinstance(j, str) and j for j in jd_files) or len(set(jd_files)) != len(jd_files):
        return "jd_files must be unique, non-empty file ids"
    return None
