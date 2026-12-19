# ADK notes (pinned: google-adk 2.14.1)

## Uploaded files in ADK's artifact service (2026-11-21, branch `refactor/artifact-storage`)
- `FileArtifactService(settings.artifacts_dir)` keeps the bytes of every uploaded CV/JD (`data/artifacts/apps/job_fit_files/users/<user>/artifacts/<kind>/<file_id>/versions/0/`, plus a `metadata.json`). `save_artifact` and `load_artifact` are called by `POST /files` and by `parse_cv`/`parse_jd` (`services/artifacts.py`: `put_file`, `get_file`).
- Why the service is called directly and not through `tool_context.load_artifact`: artifacts are keyed by `app_name`, and the chat (`advisor`) and the scoring run (`scoring_run`, its own `InMemoryRunner`) are different apps with different session ids. One fixed app name (`job_fit_files`), `session_id=None` and the `user:` filename prefix (this user's file, in any chat) give one store for both. Reads still happen only inside harness-checked tools.
- Names carry the kind (`user:cv/<id>`, `user:jd/<id>`), so a CV is not readable as a JD. The `user:` prefix is also what makes `InMemoryArtifactService` accept `session_id=None` (it refuses it without the prefix).
- Not adopted: the built-in `load_artifacts` tool (the model would read documents outside the harness, unsanitised, and the advisor would see CV text) and `SaveFilesAsArtifactsPlugin` (saves under the session id and bypasses our size, type and kind checks).
- Verified live with real PDFs through `/files` (luna): upload, score, report, apply, approve. Longest path under `data/artifacts` in that run was 147 characters with a short user id (Windows limit 260; a 64-character user id would add about 55, plus the repo path).

## Our own API instead of `get_fast_api_app` (2026-11-21, branch `refactor/own-api`)
- Why: `get_fast_api_app` brought about 40 routes we never chose (artifact upload and read with no size or kind check, `/run_live` websocket, session delete and rewind, `/list-apps`), kept sessions in memory, built its own `RunConfig`, and made ADK's loader re-import each agent folder (a second copy of the harness). Nothing in the repo showed it as a performance bottleneck; the reason is clarity and a smaller attack surface.
- What we wrote (`src/backend/api/ai.py`, about 150 lines): one `Runner(app=..., session_service=...)` per served app, `runner.run_async(user_id, session_id, new_message, run_config)`, events dumped as ADK does (`model_dump(exclude_none=True, by_alias=True, mode="json")`), SSE frames `data: <json>`, 404 when the session is not the caller's. Read from ADK `cli/api_server.py` (`/run`, `/run_sse`) and checked against our tests.
- What we left out on purpose: ADK's credential redaction (`_redact_credential_secrets`; no tool here puts auth configs in events), the `__adk_internal_` metadata filter (`public_event`), abort on client disconnect, the `/run_live` websocket, the eval and debug routes.
- Sessions: `google.adk.sessions.sqlite_session_service.SqliteSessionService(path)` (needs only `aiosqlite`; this is what `adk web` uses, one file per agent). `DatabaseSessionService` needs SQLAlchemy, which is not installed (an optional ADK extra), so it is not used. A pending approval (`adk_request_confirmation`) answered after a restart works: `tests/test_ai_api.py::test_an_approval_waiting_before_a_restart_can_be_answered_after_it` (scripted model).
- `RunConfig.max_llm_calls` (ADK default 500) is set per turn from `settings.max_llm_calls_per_turn` (30). `tool_thread_pool_config` is now possible in `api/ai.py` but not enabled (the parse tools already use `asyncio.to_thread`).
- The older sections below describe `get_fast_api_app` and `/run`; they are history.

Verified in `experiment/adk-plugin`; test: `tests/test_e2e_harness.py`.

## Approval with ADK confirmation (verified 2026-11-20, Sprint 4)
- A plugin's `before_tool_callback` sees `tool_context.tool_confirmation`: `None` on the first call, `.confirmed` True/False on the resume; `function_call_id` and `invocation_id` are the same on both calls. The tool needs no `require_confirmation` flag: the plugin calls `tool_context.request_confirmation(hint=..., payload=...)`, sets `tool_context.actions.skip_summarization = True` and returns a denial; ADK emits an `adk_request_confirmation` function call and the run ends.
- The user answers with a function response part: `{name: "adk_request_confirmation", id: <that call's id>, response: {confirmed: true}}` sent to `/ai/confirm` (our route builds this response from three fields; earlier it went to ADK's `/run`). ADK re-runs the original call, with `tool_confirmation` set. A used confirmation is dropped, so replaying it does nothing (ADK `_confirmation.py`).
- `after_tool_callback` still runs for a call the plugin denied or paused, so a pending map keyed by call id does not leak.
- Works inside a Workflow sub-branch and under `/run` (same code path). Restart recovery is now tested (sessions are in `data/sessions.db`). Not verified: a `parallel_worker` node.
- ADK does not give: expiry, binding to the content, a pending list, an audit row, or one-use across sessions: those are the `tool_approvals` row and harness step 3.

## Sub-agents and AgentTool: what we use (checked in ADK 2.14.1 source and by test, 2026-11-22)
- **We wire the Research and Application agents as `sub_agents` of the Advisor with `mode="single_turn"`** (`agents/advisor/agent.py`). ADK wraps each as a tool (private `_SingleTurnAgentTool`) named after the agent: `researcher`, `job_application`; the argument is the free-text `request` (give the harness a `ToolSpec` with a pattern, `tools/chat_tools.py`). The child runs **inline in the same session**, inherits the plugin manager (the harness sees every inner call with `tool_context.agent_name` = the child's name), and its answer goes back to the parent, which keeps the reply. `RunConfig.max_llm_calls` is shared with the parent. The Advisor's `after_tool_callback` (`wrap_research`) wraps the snapshot as untrusted data and turns a failed run into `research_failed`.
- **Approval pause works in a single_turn child** (unlike `AgentTool`, which errors "cannot resume"): the turn pauses, the user's `/ai/confirm` answer resumes it in the same chat, also after a backend restart (`tests/test_ai_api.py`, `tests/test_application_e2e.py`, `tests/test_subagent_spike.py`).
- **Child history:** `include_contents="none"` keeps earlier chat out of the child's first run, but **after a confirmation resume the child is shown the user's own typed messages** (root user events; not the parent's tool results, reports or research text) - found by the spike. Acceptable for the Application agent (trusted text); do not rely on it for a child that must never see user text. `mode="task"` isolates strictly but stalled after the resume (the parent did not reply).
- **Plain transfer (`transfer_to_agent`) is not used:** the sub-agent would speak to the user and keep the next turn, see the whole chat, and `transfer_to_agent` would need a ToolSpec.
- **A `Workflow` cannot be a sub-agent** (it is a `BaseNode`, `sub_agents` takes `BaseAgent`), so `score_jobs` keeps a hand-built nested run (which also does the chat-scoped upload checks and passes typed state).
- **`AgentTool`** (nested run, own in-memory session, parent plugins by default with `include_plugins=True`) is still the choice for a child that must see nothing of the chat and never pauses; `GoogleSearchAgentTool` (Gemini's built-in `google_search`, runs inside the model so the harness sees only the one outer call) is used inside the Research agent.
- **Chat events now include the children's own tool calls** (they are written to the chat's session), so a test that reads "the first function response" must filter by tool name.

## Serving
- `from google.adk.cli.fast_api import get_fast_api_app`; keyword-only args. Minimum: `get_fast_api_app(agents_dir=..., web=False)`. `use_local_storage=False` keeps it from writing `.adk/` state.
- Agent loader looks in `agents_dir/<name>/` (package `__init__` or `agent.py`) for an `app` (an `App`) first, then `root_agent`. Our app is `backend/agents/job_fit/agent.py:app`.
- `App(name=..., root_agent=..., plugins=[...])`; `root_agent` is typed as a `BaseNode`, so a plain `LlmAgent` works.
- Sessions are created explicitly: `POST /apps/{app}/users/{user}/sessions/{session_id}` (body `{}` or initial state). `POST /run` takes `{app_name, user_id, session_id, new_message}` and returns the list of events.
- `get_fast_api_app` also accepts `lifespan`, `extra_plugins` (list of strings), `max_llm_calls`, `auto_create_session`. Custom routers can be added to the returned FastAPI app.

## Plugins (`google.adk.plugins.base_plugin.BasePlugin`)
- Constructor: `super().__init__(name="...")`. All callbacks are `async` and keyword-only.
- `before_tool_callback(self, *, tool, tool_args, tool_context) -> dict | None`. **Returning a dict denies**: the tool never runs and the dict becomes its response.
- `after_tool_callback(self, *, tool, tool_args, tool_context, result) -> dict | None`. **It also fires for denied calls** (with the deny dict as `result`), so audit/metrics logic in `after` sees every call. Do not treat `after` as proof the tool executed.
- Other hooks available: `before/after_model_callback`, `on_model_error_callback`, `on_tool_error_callback`, `before/after_agent_callback`, `on_user_message_callback`, `before/after_run_callback`, `on_event_callback`.
- Calling agent identity: `tool_context.agent_name` (used for harness step 2/3 agent -> scope mapping).

## Findings
- Plugin registered on the `App` fires under `get_fast_api_app()` + `/run`: confirmed (before, deny, after logged; denied tool did not run).
- `adk web` was **not** tested separately. It uses the same app factory with `web=True`, so it is likely the same, but plan rule 12.1 still says to test through the API server or pytest.
- Tests run without an API key by using `tests/demo_agents/harness_demo/fake_llm.py` (a scripted `BaseLlm` that emits tool calls). Reuse it for harness tests.
- Deprecation warning: the session route uses `create_session` internally; harmless.

## Models (verified in `experiment/gemini-structured`; script: `scripts/check_models.py`)
- Models per role (since 2026-12-19): `settings.json` `models` maps each role to `gemini_model`, `openrouter_model` or `local_model` (Ollama); `settings.build_llm(role)` returns the value for `LlmAgent(model=...)` (a name for Gemini, `LiteLlm(model=...)` for OpenRouter, `LiteLlm('ollama_chat/<model>', api_base=...)` for the local one). Key names: `GEMINI_API_KEY` (alias `GOOGLE_API_KEY` accepted), `OPENROUTER_API_KEY`.
- **Gemini (`gemini-3.5-flash`): OK.** `output_schema` alone works (~4 s). A tool call plus `output_schema` in the same `LlmAgent` also works (~6 s), even though ADK reports `output_schema_and_tools=False` for this model, so the Analyst can call parse tools and return a Pydantic result from one agent.
- The Google SDK warns if both `GEMINI_API_KEY` and `GOOGLE_API_KEY` are in the environment, so `export_provider_env()` sets only `GEMINI_API_KEY`.
- **OpenRouter (`openrouter/~deepseek/deepseek-flash-latest`): OK once reasoning is off.** After fixing the key, `output_schema` alone failed because DeepSeek Flash is a reasoning model and puts its reasoning text in the reply (0/3 valid JSON by default, 0/3 with `reasoning_effort="low"`). Passing `extra_body={"reasoning": {"enabled": False}}` through `LiteLlm` gave 3/3 valid, and both live cases pass (schema only ~6.6 s, tool + schema ~3.4 s). `build_llm("openrouter")` does this by default; `OPENROUTER_REASONING=true` turns reasoning back on.
- Takeaway for the comparison: the second model needed one provider-specific setting, but the harness and schemas did not change. Count schema rejections per model in the Sprint 7 table.

## Reuse before building (what ADK 2.14.1 / installed libraries already provide)
| Need | Use | Custom code? |
|---|---|---|
| Wrap and run a tool, schema from signature, mandatory-arg check | ADK `FunctionTool` | no |
| LLM sees a tool error and retries with corrected args | ADK `ReflectAndRetryToolPlugin(max_retries=...)` (register on the `App`) | no; add when the agents exist |
| Retry with backoff for transient infra errors | `tenacity` (`AsyncRetrying`) | not used (`harness/execute.py` was deleted; node `RetryConfig` and `ReflectAndRetryToolPlugin` cover it) |
| Timeouts | stdlib `asyncio.timeout` | no |
| Debug logs of agent/tool/model events | ADK `LoggingPlugin` / `DebugLoggingPlugin` | no (but it is not an audit store) |
| OpenTelemetry tracing | ADK built-in spans + `google.adk.telemetry.setup.maybe_set_otel_providers` (reads `OTEL_EXPORTER_OTLP_ENDPOINT`; needs `opentelemetry-exporter-otlp-proto-http`; our own server must call it, ADK's web server did before). Span names seen in 2.14.1: `invoke_agent <name>`, `generate_content <model>`, `execute_tool <tool>`, `invoke_workflow`. **ADK puts message content in spans by default; `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false` turns that off.** | only extra span attributes: `chat.session_id`, `harness.*` |
| Forged or tampered function calls in session history | ADK `ToolCallIntegrityPlugin` (HMAC-stamps calls) | no; evaluate for Sprint 7 hardening |
| Fixed-order multi-step pipeline, fan-out over a list, per-step retry and timeout, early exit by route, resume | ADK `Workflow` graph (`google.adk.workflow`: `Workflow`, `node`, `RetryConfig`, `START`) | no (`agents/pipeline.py` is a graph of three small functions) |
| HTTP serving of agent runs, sessions in a SQLite file | ADK `Runner` + `SqliteSessionService` behind our own small routes (`api/ai.py`); ADK's server was dropped | only the routes and the run settings |
| The tables of app.db as code, one set of connection rules | `sqlmodel` 0.0.50 on SQLAlchemy 2.1.9 (`sqlite_strict=True` needs SQLAlchemy >= 2.0.37; SQLite here is 3.50.4, STRICT needs >= 3.37). Trial 2026-11-24, all on one temp file: STRICT tables, composite foreign keys with cascade, the partial unique index and the audit triggers are created from the classes and enforce; a bare `str` field is `VARCHAR`, which STRICT refuses, so every text column is `sa_type=Text`; `table=True` classes do not validate on creation, so JSON content is validated by the store per row; one `:memory:` connection (`StaticPool`) shared by 8 threads lost writes (26 of 200), a private temp file lost none | the schema file (`services/tables.py`), the connection rules and version check (`services/database.py`), the audit triggers |
| Store uploaded file bytes | ADK artifact service (`FileArtifactService`, adopted 2026-11-21, `services/artifacts.py`) | the `uploads` table (owner, chat, kind, display name) stays ours; ADK has no index by chat |
| Auth per agent, scopes, per-user binding, rate limit, append-only redacted audit log, approval tokens bound to payload, idempotent writes, domain rules (SSRF, recipient == apply_email) | nothing in ADK | **yes**, this is the Tool Harness |
| Long-term notes (vector memory) | `qdrant-client` (server in compose; `:memory:` mode for tests) and `fastembed` (local ONNX embeddings). Not an ADK memory service: ADK's `MemoryService` would give the model write access without our checks. Custom: the store wrapper (per-user filter, dedupe by uuid5, cap), and `ToolSpec.check` (a step-1 rule that reads the user's own messages from the session). **Machine note:** `onnxruntime` 1.32.0 and 1.31.1 crashed on `import` (access violation) in this Windows environment, and `import qdrant_client` crashes with it because it loads fastembed; the backend therefore probes the import in a child process before using them. | yes, small |
| Next.js front end: UI primitives, chat components, markdown, class merging, fonts (2026-12-03) | shadcn/ui primitives copied in (`message`, `bubble`, `input-group`, `attachment`, `textarea`, `input`, `button`; Vercel AI Elements is being deprecated into shadcn's copy-in AI Elements); `react-markdown` + `remark-gfm` + `rehype-sanitize` (shadcn's Streamdown allows images and any link, so it is not used); `clsx` + `tailwind-merge` + `class-variance-authority`; `geist` (self-hosted font); `next-themes`; `lucide-react` | the BFF route handlers, CSRF guard, SSE parsing and the event port (`events.ts`), the reducer: nothing provides them. Watch out: the shadcn CLI listed `cn` as a dependency and installed an npm package named `cn`; removed, our own `lib/utils.ts` is used |

Note: `ReflectAndRetryToolPlugin` re-calls the tool through the model, so each retry passes through the harness again (rate limit counts it, the audit log records it). That is the intended behavior.

## Harness plugin (verified in Sprint 1 day 3; test: `tests/test_e2e_harness.py`)
- `HarnessPlugin(BasePlugin)`: `before_tool_callback` builds a `ToolCall` from `tool_context` (`agent_name`, `user_id`, `invocation_id` as the request id, `function_call_id`) and returns `denial.to_dict()` to block; allowed calls are remembered by `function_call_id` so `after_tool_callback` / `on_tool_error_callback` can fill in the audit row's result and latency. A denied call also reaches `after_tool_callback`, with no pending decision, so it is skipped there.
- `on_tool_error_callback(self, *, tool, tool_args, tool_context, error)`.
- Step 2 authenticates only the user (agent tokens were removed: the agent name comes from ADK and the harness is in-process). The user's API key reaches the plugin through a contextvar set by the pure-ASGI middleware (`src/backend/api/middleware.py`); BaseHTTPMiddleware is avoided so the contextvar propagates. Outside HTTP (evals) use `harness.context.user_context(key)`.
- The middleware checks `X-API-Key` only; routes take the user from the key (`files.current_user()`), so no route has a user id to check. `/healthz`, `/metrics` and the docs are public.

## PDF parsing: opendataloader-pdf (Sprint 2)
- `opendataloader-pdf==2.5.23` (needs Java; 17 present). `opendataloader_pdf.convert(input_path=[...], output_dir=..., format="text")` writes `<name>.txt`.
- Has built-in `sanitize`, `filter_hidden_text`, `content_safety_off`. We keep the hidden-text filters but NOT `sanitize`, which masks emails and URLs that we need (candidate email, apply address).
- Two-column PDFs read in the right order, but heading boundaries can merge ("AWS Nice to have"): the intake model must tolerate that.
- `fpdf2` (dev dependency) only generates the synthetic PDFs in `scripts/make_data.py`.

## Sync vs async tools (verified in ADK 2.14.1)
- `FunctionTool` runs a plain `def` tool inline on the event loop (`google/adk/utils/_sync_runner.py`), so a slow sync tool blocks the whole server.
- Opt-in fix: `RunConfig(tool_thread_pool_config=ToolThreadPoolConfig())`. `get_fast_api_app()` builds its own `RunConfig` for `/run` and nothing exposes this option, so we could not enable it with ADK's server. Our own run route (`api/ai.py`) can; it is not enabled yet.
- So blocking work (PDF -> text via Java) uses `async def` + `asyncio.to_thread`. Revisit if ADK exposes the option on the server.

## Tools + output_schema (Sprint 2 day 3, ADK 2.14.1)
- An `LlmAgent` with both `tools` and `output_schema` gets ADK's internal `SetModelResponseTool` (`set_model_response`) to deliver the final answer. The harness would refuse it as `unknown_tool`, so `HarnessPlugin` exempts it by type (`isinstance(tool, SetModelResponseTool)`): no side effect, ADK validates it against the schema.
- Gemini `gemini-3.5-flash`: works, F1 1.00 on all 14 documents.
- OpenRouter `google/gemma-4-26b-a4b-it` (via LiteLLM): unreliable with tools + `output_schema` (4 runs: one empty reply, two malformed `set_model_response` calls, one hang). Not fixed. If a second model is needed for the comparison, fall back to: tools only, JSON schema in the prompt, validate with Pydantic, one corrective retry.
- `run_intake` raises `IntakeError` unless the parse tool actually returned a document, because `{}` validates as an empty profile and would otherwise pass as a successful extraction.

## Sessions and workflows (Sprint 3 day 3, ADK 2.14.1)
- Create a session with initial state through `POST /apps/{app}/users/{user}/sessions` with body `{"session_id": ..., "state": {...}}`. The older route `POST /apps/{app}/users/{user}/sessions/{session_id}` is deprecated and treats the whole body as the state dict (so `{"state": {...}}` there nests it one level too deep).
- ADK 2.x has a graph workflow engine, `google.adk.workflow`: `Workflow(edges=[...])`, `FunctionNode`, `JoinNode`, `node(fn, parallel_worker=True, max_parallel_workers=N, retry_config=RetryConfig(...), timeout=...)`, `require_confirmation`, checkpoint/resume (`rerun_on_resume`). Found only after writing a custom `BaseAgent` pipeline (`agents/pipeline.py`); candidate to replace it (see progress.md).
- `_ParallelWorker`: one failing item cancels its siblings and re-raises, so per-item failure isolation must be done inside the item node (catch and return a failure record).

## Workflow graph in practice (Sprint 3 experiment, ADK 2.14.1; `agents/pipeline.py`)
- `Workflow(name=..., edges=[(START, a, {"ok": b, "reject": c}), (b, d)])`; a node sets `ctx.route = "ok"` to choose the branch. `App(root_agent=workflow)` works and `/run` serves it.
- A function node takes `ctx: Context` and/or `node_input`; `ctx.state` (not a dict: use `ctx.state["k"]`), `ctx.user_id`, `ctx.run_node(...)`. `yield Event(message=..., state={...})` emits a visible text event.
- Run an agent from a node with `await ctx.run_node(agent, node_input="...", use_sub_branch=True)`. The agent sees only that message (isolated history). The calling node must have `rerun_on_resume=True`, or ADK raises. The agent's final reply comes back as a string, or as an already-parsed dict when the reply is JSON.
- `node(fn, parallel_worker=True, max_parallel_workers=3)` fans a node out over a list. A failing item cancels its siblings, so catch errors inside the item and return a failure record.
- Per-node `retry_config=RetryConfig(max_attempts=2, initial_delay=2.0, jitter=0.0)` retries a node that raises (an API error); `timeout=` bounds it. Verified by a test with a model that fails once.
- Agent names in a graph must be unique, so each step has its own harness identity (`analyst_intake`: read documents; `analyst_scoring`: also `fit:write`).
- Do not run agent nodes with `asyncio.gather` inside a node (ADK says to await `run_node` directly); intake and scoring for one JD therefore run in sequence (48-51 s for 3 JDs vs about 30 s when they overlapped).
