# ADK notes (pinned: google-adk 2.14.1)

Verified in `experiment/adk-plugin`; test: `backend/tests/test_plugin_fires.py`.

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
- Tests run without an API key by using `backend/agents/job_fit/fake_llm.py` (a scripted `BaseLlm` that emits tool calls). Reuse it for harness tests.
- Deprecation warning: the session route uses `create_session` internally; harmless.
