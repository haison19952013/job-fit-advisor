"""The pipeline: an ADK `Workflow` graph, deterministic code with no LLM of its own (plan section 3).

    START -> check_input --ok--> score_each_jd (parallel, 3 at a time) -> write_report
                         --reject--> reject

The Analyst does the reading and judging, one agent per step (`analyst_intake`, `analyst_scoring`),
each run as an isolated node that sees only its own message. This graph decides what runs, how
many JDs are accepted, what happens when one fails, and where results go. Every tool call the
agents make still goes through the one HarnessPlugin registered on the App.

Input is session state: `cv_file` and `jd_files` (file ids from POST /files, or sample file names).
Output is a final event with the report id; the Markdown is fetched from GET /reports/{id}.
"""

import uuid

from google.adk.agents.context import Context
from google.adk.events import Event
from google.adk.workflow import START, RetryConfig, Workflow, node

from src.backend.agents.intake.builder import build_analyst
from src.backend.agents.intake.output import IntakeError, parse_model_output
from src.backend.agents.scorer.builder import build_scorer
from src.backend.schemas.contracts import JobSpec
from src.backend.services.memory import remember_score
from src.backend.services.report import render_report
from src.backend.services.store import get_store
from src.config import settings

# An API error (rate limit, 5xx, network) retries the step once; a model that answers badly does not.
STEP_RETRY = RetryConfig(max_attempts=2, initial_delay=2.0, jitter=0.0)


def get_model():
    """The model for every Analyst step. A function so tests can swap it."""
    return settings.build_llm()


def _check_input(cv_file, jd_files) -> str | None:
    if not isinstance(cv_file, str) or not cv_file:
        return "session state needs cv_file (a file id)"
    if not isinstance(jd_files, list) or not jd_files:
        return "session state needs jd_files (a non-empty list of file ids)"
    if len(jd_files) > settings.limits.max_jds:
        return f"at most {settings.limits.max_jds} job descriptions per request"
    if not all(isinstance(j, str) and j for j in jd_files) or len(set(jd_files)) != len(jd_files):
        return "jd_files must be unique, non-empty file ids"
    return None


async def check_input(ctx: Context):
    problem = _check_input(ctx.state.get("cv_file"), ctx.state.get("jd_files"))
    if problem:
        ctx.route = "reject"
        return f"error: {problem}"
    ctx.route = "ok"
    return list(ctx.state["jd_files"])


async def reject(node_input: str):
    yield Event(message=node_input)


def _step(agent):
    return node(
        agent, rerun_on_resume=True, timeout=settings.limits.step_timeout_s, retry_config=STEP_RETRY
    )


async def score_one_jd(ctx: Context, node_input: str) -> dict:
    """Intake then scoring for one JD. A failure is returned, not raised: raising from a parallel
    worker would cancel the other JDs, and one bad posting must not stop the rest."""
    jd_file, cv_file, model = node_input, ctx.state["cv_file"], get_model()
    cv_id, jd_id, store = f"cv:{cv_file}", f"jd:{jd_file}", get_store()
    # Start clean: rows from an earlier run must never stand in for this run's parse or score
    # (a denied or skipped tool call would otherwise leave the old row to be accepted).
    store.delete_document(ctx.user_id, jd_id)
    store.delete_fit_result(ctx.user_id, cv_id, jd_id)
    store.delete_job(ctx.user_id, jd_id)
    try:
        raw = await ctx.run_node(
            _step(build_analyst("jd", model, name="analyst_intake")),
            node_input=f"Parse this jd. file_id: {jd_file}",
            use_sub_branch=True,
        )
        if store.get_document(ctx.user_id, jd_id) is None:
            # a denied or failed parse leaves nothing to extract: any answer would be invented
            return {"jd": jd_file, "error": "the document was not read"}
        spec = parse_model_output(JobSpec, raw)
        flags = store.get_flags(ctx.user_id, jd_id)  # the parse tool's own check
        spec = spec.model_copy(update={"suspicious_content": bool(flags)})
        # Stored before scoring: save_fit_result reads the posting's minimum years from it (never
        # from the model). It is also the validated fields the Application agent may see, so it is
        # removed again if no score is saved.
        store.put_job(ctx.user_id, jd_id, spec)
        await ctx.run_node(
            _step(build_scorer(model, "analyst_scoring", cv_id, jd_id)),
            node_input=f"Score this CV against this JD.\ncv file_id: {cv_file}\njd file_id: {jd_file}",
            use_sub_branch=True,
        )
        if not any(r.jd_id == jd_id for r in store.fit_results(ctx.user_id, cv_id)):
            store.delete_job(ctx.user_id, jd_id)
            return {"jd": jd_file, "error": "no valid score was saved"}
        remember_score(ctx.user_id, cv_id, jd_id)  # memory: numbers and a hash, never text
    except IntakeError as e:
        store.delete_job(ctx.user_id, jd_id)
        return {"jd": jd_file, "error": str(e)[:120]}
    except Exception as e:  # noqa: BLE001  (model/API failure after the step's retries)
        store.delete_job(ctx.user_id, jd_id)
        return {"jd": jd_file, "error": f"{type(e).__name__}: {str(e)[:100]}"}
    return {"jd": jd_file, "spec": spec.model_dump()}


score_each_jd = node(
    score_one_jd,
    rerun_on_resume=True,
    parallel_worker=True,
    max_parallel_workers=settings.limits.concurrency,
)


async def write_report(ctx: Context, node_input: list):
    cv_id, store, user_id = f"cv:{ctx.state['cv_file']}", get_store(), ctx.user_id
    wanted = [f"jd:{item['jd']}" for item in node_input]
    jobs = {f"jd:{i['jd']}": JobSpec(**i["spec"]) for i in node_input if "spec" in i}
    failed = {i["jd"]: i["error"] for i in node_input if "error" in i}
    saved = {r.jd_id: r for r in store.fit_results(user_id, cv_id)}
    results = [saved[j] for j in wanted if j in saved]
    if not results:
        yield Event(message=f"error: no job could be scored ({failed})")
        return
    missing = [j for j in wanted if j not in saved]
    report_id = uuid.uuid4().hex
    store.put_report(user_id, report_id, cv_id, render_report(cv_id, results, missing, jobs))
    note = f" failed: {sorted(failed)}" if failed else ""
    yield Event(message=f"report_id: {report_id}{note}", state={"report_id": report_id})


pipeline = Workflow(
    name="pipeline",
    edges=[
        (START, check_input, {"ok": score_each_jd, "reject": reject}),
        (score_each_jd, write_report),
    ],
)
