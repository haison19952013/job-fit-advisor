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

## Models (verified in `experiment/gemini-structured`; script: `scripts/check_models.py`)
- Provider switch: `LLM_PROVIDER=gemini|openrouter` in `.env`; `settings.build_llm()` returns the value for `LlmAgent(model=...)` (a name for Gemini, `LiteLlm(model=...)` for OpenRouter). Key names: `GEMINI_API_KEY` (alias `GOOGLE_API_KEY` accepted), `OPENROUTER_API_KEY`.
- **Gemini (`gemini-3.5-flash`): OK.** `output_schema` alone works (~4 s). A tool call plus `output_schema` in the same `LlmAgent` also works (~6 s), even though ADK reports `output_schema_and_tools=False` for this model, so the Analyst can call parse tools and return a Pydantic result from one agent.
- The Google SDK warns if both `GEMINI_API_KEY` and `GOOGLE_API_KEY` are in the environment, so `export_provider_env()` sets only `GEMINI_API_KEY`.
- **OpenRouter (`openrouter/~deepseek/deepseek-flash-latest`): OK once reasoning is off.** After fixing the key, `output_schema` alone failed because DeepSeek Flash is a reasoning model and puts its reasoning text in the reply (0/3 valid JSON by default, 0/3 with `reasoning_effort="low"`). Passing `extra_body={"reasoning": {"enabled": False}}` through `LiteLlm` gave 3/3 valid, and both live cases pass (schema only ~6.6 s, tool + schema ~3.4 s). `build_llm("openrouter")` does this by default; `OPENROUTER_REASONING=true` turns reasoning back on.
- Takeaway for the comparison: the second model needed one provider-specific setting, but the harness and schemas did not change. Count schema rejections per model in the Sprint 7 table.
