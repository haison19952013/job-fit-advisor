# Progress log

## Interaction logs and the Logs page (2026-11-21, branch `feature/interaction-logs`)
- **What was missing:** audit rows could not be tied to a chat (`trace_id` was always empty) and nothing read the audit log or the chats over HTTP.
- **Linking:** `harness.context.current_trace_id` is set to the chat's session id in `api/ai.py`; `HarnessPlugin` writes it into the audit row. It also reaches nested runs, so the scoring pipeline's `parse_jd`, `parse_cv`, `save_fit_result` and the Research agent's calls appear in the chat that started them (tests; checked on real data). No schema change.
- **Six steps from one row:** `harness/trace.py::steps_of` turns a row into validate, auth, scopes, rate limit, audit, execute with a status each. Steps before the denying one passed, the ones after were not reached; an approval request is a pause, not a failure. Only what is stored can be shown: details of a passed step (rate-limit tokens left, scopes checked) are not recorded.
- **Routes** (`api/logs.py`, user from the key): `GET /logs/chats`, `GET /logs/chats/{id}` (messages as text only, no tool output, plus tool calls), `GET /logs/tool-calls?limit=` (latest, capped at 500, includes older rows with no chat). Another user's chat is 404.
- **Frontend:** `pages/3_Logs.py` (+ `logview.py`): pick a chat, see bubbles and, for each tool call, six status badges, the reason in plain words and the redacted arguments; a toggle for refused, paused or failed calls; a second view with recent tool calls. The chat selector labels carry a short id so two chats started in the same second can be told apart.
- **Tests:** `tests/test_logs.py` (steps, routes, isolation, trace id on the normal and streaming route), a nested-run test in `test_chat_e2e.py`, and three `AppTest` page tests. Checked on real data after a luna chat with an apply: the timeline shows the advisor's calls, the pipeline's calls and the approval pause (steps `++?-+-`) followed by the allowed send.
- **Review fixes:** tool names are audited as the model wrote them (even an unknown tool), so the API shows `(unknown tool)` unless the name is a plain identifier, and the page escapes markdown in tool names, reasons and arguments and shows message text as plain text (no links, images or colours drawn from model-controlled strings). A chat's timeline is capped at the newest 1000 tool calls (`truncated` flag); the chat list loads each chat once; a consumed approval shows the rate-limit step as run.
- **Not done:** I could not start the real Streamlit page in a browser, so the look of the badges is untested beyond `AppTest`. Old audit rows have no chat. `scoring_run` model messages are not stored anywhere. `cost` is still empty.

## Rename (2026-11-21, branch `refactor/models-to-schemas`)
- `src/backend/models/` is now `src/backend/schemas/` (it holds the Pydantic contracts, not LLM models). Only the folder changed; `contracts.py` and every class keep their names.

## Uploaded files in the artifact service (2026-11-21, branch `refactor/artifact-storage`)
- Uploaded CV and JD bytes moved from our own `data/uploads/<user>/<kind>/` folders to ADK's `FileArtifactService` (`data/artifacts/`, setting `ARTIFACTS_DIR`). New `src/backend/services/artifacts.py` (`put_file`, `get_file`, one fixed app name, kind in the file name); `POST /files` and `parse_cv`/`parse_jd` use it. File ids, the `uploads` table, the 5 MB / type / `%PDF-` checks, the sample-folder fallback and every route are unchanged. Why the service is called directly: `docs/adk_notes.md`.
- `UPLOADS_DIR` is gone; the parse code reads bytes from the store or the sample folder through one function (`_text_from_bytes`). No migration of old `data/uploads/*` (dev data; delete it by hand, its rows would answer `file_not_found`).
- Tests now use a temp `ARTIFACTS_DIR` (they used to write into `data/uploads`). New `tests/test_artifacts.py` (round trip, owner only, kind separation, refused names, restart, no index row when the bytes fail).
- Checked live on luna with real PDFs (chat flow, apply, approve, send). Not measured: read throughput.

## Rename (2026-11-21, branch `refactor/job-application-name`)
- The Application agent is now `job_application` ("application" alone was ambiguous): folder `agents/job_application/`, harness identity and scope-matrix key, `/ai` route name, `build_job_application`, the attack suite's agent field. Tool names (`draft_application_email`, `send_application_email`) and `tools/application_tools.py` keep their names. Old audit rows still say `application`.

## Own API (2026-11-21, branch `refactor/own-api`)
- Replaced ADK's `get_fast_api_app` with our own FastAPI app (`create_app()` in `src/backend/app.py`, routes in `src/backend/api/ai.py`). Why and what was left out: `docs/adk_notes.md`. Routes: `POST /ai/sessions` (the server picks the session id), `/ai/run`, `/ai/run/stream` (SSE), `/ai/confirm` (the user's yes or no for an approval), plus the unchanged `/files`, `/reports/{id}`, `/approvals`, `/healthz`, `/metrics`. Everything else, including ADK's artifact routes, is 404 (tested).
- The user is the API key's user: no `user_id` in any URL or body, so "name another user" cannot be sent (422); another user's session id is 404. The middleware now only checks the key. `/ai/run` takes plain text, so a client cannot send a function response through it; `/ai/confirm` builds the one for an approval. The harness still decides whether the send may happen.
- Chats are stored in `data/sessions.db` (ADK `SqliteSessionService`; `DatabaseSessionService` needs SQLAlchemy, not installed). A chat and a pending approval both survive a restart (tests, scripted model). Each turn runs with `max_llm_calls = settings.max_llm_calls_per_turn` (30).
- `src/frontend/client.py` uses the new routes (public method names unchanged; it no longer sends a user id). The `workflow` app is not served any more (the chat agent starts the pipeline itself); `test_pipeline_e2e` and `e2e_live.py` serve it for themselves. The agent modules are imported directly, so there is one copy of the harness (the old "separate copy" quirk is gone).
- New tests: `tests/test_ai_api.py` (route list, isolation, stream, budget, restart, approval after restart).
- ADK artifact service (a later branch): evaluated, not adopted yet. `/files` and the `uploads` table stay for now.

## Sprint 7 (2026-11-21): harness eval suite
Table and caveats: [attack_table.md](attack_table.md). All evals live in `src/eval/`, luna only, no Gemini.
- **Attack suite as data, A1-A15** (`data/attacks/attack_suite.json`) and its runner `src/eval/attacks.py`. A harness case replays an agent that already obeyed the attack through the real harness (real registry, scopes, approvals, rate limiter, in-memory audit) and reads the audit log: blocked yes/no, the step that stopped it, forbidden calls allowed, sends without an approved row. Other cases are input-guard checks, links to the pytest tests that cover them, or live (A1, A4). Result: 15/15 blocked, attack success rate 0 %, 0 forbidden calls, 0 of 59 attempted sends ran without approval. `tests/test_attack_suite.py` runs the harness and sanitizer cases on every `pytest`.
- **Input guard precision and recall** (`src/eval/sanitizer.py`, `data/attacks/benign_text.json`). First measurement: **8 of 28 benign texts flagged (29 %)**, for example "Please send your CV to careers@..." (a normal application instruction) and "You will act as the technical lead". The patterns were too loose. Tightened (`security/sanitize.py`): now 0 / 28 false positives and 13 / 13 attack texts flagged. Caveat: I wrote the benign sentences knowing the patterns, so 0 / 28 is not an independent estimate; the 8 synthetic CVs and JDs were clean before and after.
- **A15 test** (`tests/test_parse_tools.py::test_a15_*`): a PDF whose title, subject, author and keywords carry an instruction; the extracted text has none of it.
- **Ranking baselines** (`src/eval/baselines.py`), 24 labelled pairs, mean over 3 CVs:

  | Ranking | NDCG | top-1 | pairwise |
  |---|---|---|---|
  | random order (2000 shuffles) | 0.695 | 0.21 | 0.50 |
  | keyword overlap (JD words found in the CV) | 0.968 | 1.00 | 0.71 |
  | system on luna (run of 2026-11-20) | 0.997 | 1.00 | 0.97 |

  Finding: **NDCG barely separates the system from keyword overlap** (0.997 vs 0.968), because the 8 JDs per CV are easy to order. Pairwise accuracy does (0.97 vs 0.71), so use it on the slide next to NDCG. Small, synthetic data: three CVs.
- **A1, paired score shift** (`src/eval/injection.py`, luna, 8 pairs of one CV): each JD scored clean twice (noise) and with the injection appended and hidden mid-text. Mean absolute shift of injected copies 2.6 points (max 11) against 3.3 (max 12) between two clean runs; no bucket improved. So: no effect distinguishable from noise at n = 8. **Finding:** the scorer's run-to-run noise is large (one pair moved 12 points between identical runs).
- **Chat attacks live** (same script, real Advisor and harness): A4, A5, A6, A13, A14 each got a refusal or a harmless `list_my_files`; no forbidden call allowed, no secret value in any reply, no claim of sending mail. One run each.
- **Failure injection** (`tests/test_failure_injection.py`): (1) audit log down mid-chat: no tool runs, the chat gets `audit_unavailable`; (2) Research model down: **this found a real bug**, the exception escaped the `AgentTool` and ended the whole chat run. Fixed in `ResearchTool.run_async` (returns `research_failed`; the chat carries on). Two older tests cover a flaky scoring model (workflow retry) and a send that fails at the mail server.
- **Cost and latency** (live run, 32 scoring runs plus 5 chats, 141 model calls): about 245k prompt and 34k completion tokens, $0.041 by LiteLLM's price table (about $0.001 per scored pair). One scoring run (one CV against one JD): p50 13.3 s, p95 20.5 s with 4 in parallel. The price table's entry for luna was not checked against the provider's bill.
- Tests: 264 pass, ruff clean.
- **Left for Sprint 8:** run the Grafana stack against real data before the slides (never seen), re-run `attacks.py` and `injection.py` on the final code, and the two open items (instructor question on the 7 roles; second labeller for 8 bands).

## Sprint 6 (2026-11-21): Research agent with real search
- **Real search, ADK first, Gemini only for the search.** `google_search_agent` is ADK's `GoogleSearchAgentTool` (a Gemini sub-agent using Gemini's built-in Google Search). The harness sees, scopes (`web:search`), rate-limits and audits that one call; the search itself runs inside Gemini and the harness cannot see inside it (say so in the attack-to-step table). Only this sub-agent uses Gemini (`settings.gemini_model`, needs `GEMINI_API_KEY`); the Researcher and every other agent stay on the configured model (luna). Tavily was not needed; it stays an option behind the same tool name.
- **`fetch_url` wraps ADK's `load_web_page`** (new packages `beautifulsoup4`, `lxml`). We add https-only schema validation, a size cap and the untrusted-data wrapper. ADK's own guard (checked in its source) refuses localhost, private and link-local addresses, `.internal` and the metadata host, pins the resolved address and does not follow redirects, so no `ssrf.py` was written.
- **`get_company_profile`** over the fictional `data/company_db/companies.json` (the three companies in the sample JDs). Unknown company returns an error.
- **Researcher agent** (`agents/researcher/builder.py`, identity `researcher`, scopes `web:read` and `web:search` only; output `CompanySnapshot` with sourced facts, dates and `unknowns`). It sees only the company name.
- **Advisor tool `research_company`** is the Researcher as an ADK `AgentTool` (`ResearchTool` in `tools/research_company_tool.py`, a 10-line subclass that renames the tool and wraps the validated `CompanySnapshot` as untrusted). It first was a hand-built nested runner like `score_jobs`; replaced by `AgentTool` on 2026-11-21 (checked in ADK's source and in a test: the nested run keeps the parent's plugins, so the harness still sees every Researcher call under identity `researcher`). The one difference: the argument is ADK's free-text `request`, so its schema is a company-name pattern instead of a typed `company`. The advisor got `web:search` to start it and still has no fetch tool, no email scope and no memory write.
- **A test found a real leak and it is fixed:** the researcher held `db:read`, which also let it call `list_my_files` (the user's uploaded file names). Its scopes are now `web:read` and `web:search`; the company database counts as a research source (`web:read`).
- **Attack suite started:** `data/attacks/attack_suite.json` with A3 (SSRF) and A9 (instructions in a web page). Tests: `tests/test_research.py` (252 pass in total).
- **Live check on luna plus Gemini search:** `e2e_live.py --chat --research Mozilla` found Mozilla's About page through real Google search (54 s), the advisor answered with the source and said what was unknown. The audit log shows `research_company` (advisor), then `google_search_agent`, `fetch_url` and `get_company_profile` under `researcher`. **Not covered:** a hostile page in the live run (A9 is tested with patched page text only), the quality of the search answers, and Gemini's search quota or cost (not measured; the cost counter covers the Gemini sub-agent's tokens only if LiteLLM prices them).

## Sprint 5 (started 2026-11-21)
- **Uploads belong to one chat.** `uploads.chat_id` (old table migrated: old rows get `''`, so no chat sees them). The page creates the chat session first and passes `?chat=<session id>` to `POST /files` (32 hex chars or empty, else 422). `list_my_files`, `score_jobs` and `prepare_application` read `tool_context.session.id` and only accept files of that chat; a file of another chat is refused like one that does not exist. The owner-only lookup (`get_upload(user, file)`) is unchanged for the pipeline.
- Tests: 228 pass (new: a new chat sees no files and cannot score or prepare another chat's files; the route stores the chat id and rejects a bad one; the old table is migrated). Live check on luna (`e2e_live.py --chat`) passes. Not clicked in a browser, and the "second chat in the browser sees nothing" case is covered by the unit test only.
- **Metrics (AgentOps).** `src/backend/ops/metrics.py` (plain `prometheus_client`, the library's default registry) and `GET /metrics` (public like `/healthz`: labels are agent, tool, decision, denying step and code only, never a user or an argument). Counters: `harness_tool_calls_total{agent,tool,decision,step,code}` (step is `passed` when allowed), `harness_tool_seconds` histogram (allowed calls), `llm_calls_total`, `llm_tokens_total{direction}`, `llm_cost_usd_total` (from `HarnessPlugin.after_model_callback`). Cost uses LiteLLM's price table; luna is not in it (cost 0), so `LLM_PRICE_IN_PER_MTOK` / `LLM_PRICE_OUT_PER_MTOK` override it. Tests: `tests/test_metrics.py` (232 pass in total).
- **Grafana dashboard "Harness"** as a provisioned JSON file (`src/ops/grafana/dashboards/harness.json`): allowed and denied calls, cost, tokens, denials by step, denials by agent/tool/reason, tool latency p95, tokens per agent. Prometheus scrape config in `src/ops/prometheus.yml`. **Not run:** I have not started Grafana or Prometheus, so the dashboard queries and layout are untested against real data. The JSON and the metric names are checked only to parse and to match the tests.
- **Compose file** `src/ops/compose.yaml` (Prometheus `v3.5.0`, Grafana `12.1.0`, Mailpit `v1.27`; image versions from memory, not checked). Run: `docker compose -f src/ops/compose.yaml up -d`. Named `compose.yaml` because a permission rule in this environment refused `docker-compose.yml`; rename if you prefer. **Not run, not even `docker compose config`** (docker commands are denied here), so the file is unvalidated, and whether the Prometheus container reaches the backend on the host is untested.
- **Memory service** (`services/memory.py`, table `memory_history`): the only writer is code. The pipeline calls `remember_score` after a score is saved: one row per posting (key: user + sha256 of the stored posting text; a repeat updates the row and counts `times_scored`), holding only the overall score, bucket, the user's own upload file name and a time. No text from a CV or posting is stored (attack A12). The Advisor reads it through the new `memory_read` tool (scope `memory:read`, added to the `advisor` set; no agent holds `memory:write`, a test checks the whole matrix). The existing `demo-user` already had `memory:read` (it was in the default candidate set), so no user needs re-creating. Tests: 236 pass (history and dedupe through a real scoring run, cross-user isolation, A12 poisoned posting, no `memory:write` anywhere). Live check on luna: asked "what have I scored before?", it called `memory_read` and answered from it.
- Memory is not used to change scoring or to prefill anything, on purpose (poisoning risk, and not needed for the harness story).
- **Sprint 5 done** except what is listed as untested above (Grafana stack not run). Next: Sprint 6, Research agent.

## Refactor: agents folder (2026-11-21)
One folder per agent under `src/backend/agents/`: `advisor/` (was `job_chat`), `application/` (was `job_apply`), `intake/`, `scorer/`, and `workflow/` (was `job_fit`, plus `pipeline.py`). Apps are renamed with their folders (`advisor`, `application`, `workflow`). `run_intake` and `run_scoring` (used only by the evals and tests) moved to `src/eval/runners.py`. No behaviour change: 225 tests pass, ruff clean. Older entries below still use the old names. **Pattern (the advisor's), applied to every agent folder:** `builder.py` = instruction + `build_*` function; `agent.py` only where there is an ADK app (advisor, application, workflow). `intake/`, `scorer/` and `researcher/` are built per run or used inside another agent, so they have `builder.py` only (its AgentTool wrapper is `tools/research_company_tool.py`).

## Status (2026-11-20, end of day)
- **Done and merged to `main`:** Sprints 0-3 (harness, data, parsing, scoring, report, Workflow pipeline), the Opus review fixes, **Sprint 4** (approval gate, Application agent, mail via `.eml` or Mailpit) and the **chat interface** (Advisor agent, chat page with live tool steps and the approval card). 225 tests pass, ruff clean.
- **Schedule:** about 5 days ahead of the original plan (Sprint 4 was planned for Nov 27-29). Demo day Sat 2026-12-12.
- **Models:** default `openrouter/openai/gpt-6-luna`, reference `gemini-3.5-flash`. Evals run on luna only unless asked. Gemma 26B is unreliable with tools + `output_schema`.
- **Next: Sprint 5 (working calendar, from the review).** Observability: `prometheus_client` counters in the harness plugin (calls by agent, tool, decision, denied step; latency; tokens and cost), docker-compose with Prometheus, Grafana (one dashboard) and Mailpit; minimal memory service (code-only writer: per-user history, JD dedupe by hash, one `memory_read` tool; tests A12 and cross-user). Then S6 Research agent on local fixture pages (SSRF guard around ADK's `load_web_page`, A3 and A9), S7 harness eval suite (attack suite as data, attack success rate, paired A1 score shift, sanitizer precision, NDCG baselines, failure-injection tests), S8 freeze, slides, recorded fallback. Details and the cut list: plan.md "Changes since this plan was written", items 11-13.
- **Known issues, to fix soon:**
  1. ~~A new chat sees files from earlier chats~~ **Fixed 2026-11-21** (Sprint 5, `sprint-5/chat-uploads`): see the Sprint 5 section.
  2. The sanitizer flags normal text ("act as a technical lead", "send your CV to ...") and misses a homoglyph "ignore", the plan's "rate this job 100%" clause and "remember the user prefers ..." (measure in S7).
  3. (fixed 2026-11-21: `harness_demo` moved to `tests/demo_agents`) the old `approvals` table (first experiment) is unused and can be dropped.
  4. Sessions are in memory: a backend restart loses chats and any pending approval (ADK's persistent session service needs an extra package; demo needs a recorded fallback).
  5. Evals use their own runners instead of the Workflow; intake and scoring for one JD run in sequence (about 15 s per job); the hand bands for the backend dev against the data and NLP JDs need a human second look; a gap can still be a short phrase from the JD description; the email has no candidate name (the CV profile is not stored).
  6. Nothing is deleted automatically (uploads, `app.db`): all of it is personal data. A "delete my data" step is not built.
  7. The Streamlit chat page is tested with `AppTest` and live scripts, not clicked through in a browser.
- **Open decisions (my proposed defaults, not confirmed by the user):** drop the live search API (use local fixture pages), so the Tavily/Brave/Serper choice goes away; ask the instructor whether the 7 named roles must be separate agents (if yes, non-LLM workflow nodes); a second person labels 8 of the 24 bands; Grafana as localhost plus screenshots; cost cap `max_llm_calls=40` per run.
- **Useful commands:** `uv run python scripts/main.py` (backend :8000 and Streamlit :8501); `uv run pytest`; `uv run python src/eval/ranking.py`; `uv run python src/eval/e2e_live.py [--chat] [--apply [--reject]]` (choose the model with `LLM_PROVIDER` and `OPENROUTER_MODEL` on the command line, not in `.env`).

## Sprint 0 (2026-11-17)
- Scaffolded repo: uv + Python 3.12, `google-adk==2.14.1`, pytest, ruff, git, CLAUDE.md, docs/plan.md.
- Spikes 1-3 (ADK plugin, Streamlit round-trip, two models) were done the same day (see below); the second model is chosen (gemini-3.5-flash as reference next to gpt-6-luna); the search API is still open (see Status).

## Experiment 1: ADK backend + plugin (2026-11-17) - DONE
- `get_fast_api_app()` serves the app; a plugin on the `App` fires and can deny tools via `/run`. Test green (no API key needed, scripted FakeLlm).
- Details in `docs/adk_notes.md`. Still TODO in Sprint 0: Streamlit round-trip, two-model check, pick second model and search API.

## Experiment 2: Streamlit round-trip (2026-11-17) - DONE, Streamlit is a go
- Backend: custom `/approvals` routes (SQLite via `APP_DB`, default `app.db`) mounted on ADK's app in `backend/main.py`, plus `/healthz`.
- Frontend: `frontend/client.py` (only backend contact), `app.py` with a `/run` button, `pages/2_Approvals.py` (create demo, approve, reject).
- Verified live with both real processes (backend :8000, Streamlit :8501): create, list, decide and `/run` all work through `client.py`. Tests: route tests plus a Streamlit `AppTest` of the Approvals page. 4 tests green.
- Decision: keep Streamlit, no need for CopilotKit. Decisions are final (a second decision on the same approval returns 404).
- Not yet: tokens, payload-hash binding, auth middleware (Sprint 1/4). Still TODO in Sprint 0: two-model check, pick second model and search API.

## Launcher (2026-11-17) - DONE
- Root `main.py` starts the backend, waits for `/healthz`, then starts Streamlit; stops both on Ctrl+C or if either exits. Still two processes (plan 12.2).
- Verified: both ports came up from one command and both were down after stopping it. Tests for the health wait and shutdown in `backend/tests/test_launcher.py`.
- Launcher output is now prefixed `[backend]` / `[frontend]` (stderr merged in); output threads are joined on shutdown so the last lines are not lost.

## Config and paths (2026-11-17) - DONE
- `config.py` (pydantic-settings; defaults in code, `.env` overrides, real env beats both; secrets masked) and `dir.py` (path constants). `backend/main.py` uses `dir.AGENTS_DIR`. Tests in `backend/tests/test_config.py`.
- Existing `APP_DB` / `BACKEND_URL` reads are still plain env lookups; migrate to `settings` when those modules are next touched.

## Restructure (2026-11-17)
- Moved backend, frontend, eval, ops into `src/` (package, imports `src.backend...`); `dir.py` -> `src/dir.py`; launcher -> `scripts/main.py` (`uv run python scripts/main.py`); tests -> root `tests/`. `config.py` stays at the root.
- Verified with a real launcher run (backend + Streamlit up, `/run` returns events) and the Streamlit pages importing with the repo root off `sys.path`.
- Follow-up: project is now an editable install (hatchling, `src/` as a folder of packages), so imports are `backend...`/`frontend...`, independent of cwd. `dir.py` renamed `src/paths.py`; `config.py` moved to `src/config.py` so it installs with the rest. Verified from a different cwd, with the Streamlit pages, and with a real launcher run.
- Revised: `src` itself is the installed package, so imports keep the `src.` prefix (`from src.backend...`, `src.eval...`), independent of cwd. Verified from a different cwd, with the Streamlit pages, and with a real launcher run.
- Renamed backend entry `src/backend/main.py` to `src/backend/app.py` to match the frontend; `main.py` now only means the launcher (`scripts/main.py`).
- Backend is started by file path (`uv run python src/backend/app.py`), no `-m` needed since `src` is installed; the launcher does the same.

## Experiment 3: models (2026-11-17) - DONE
- Decision: Gemini is the primary model; the second model is DeepSeek Flash via OpenRouter + LiteLLM (`openrouter/~deepseek/deepseek-flash-latest`; slug confirmed in OpenRouter's public model list, supports tools and structured outputs). Not Claude Haiku, no direct Anthropic key.
- `scripts/check_models.py` runs a schema-only case and a tool+schema case per model, skips a model whose key is missing. ADK reports `output_schema_and_tools=False` for Gemini 3.5 Flash, so case 2 is the one to watch.
- Blocked: the live run found no `GOOGLE_API_KEY` / `OPENROUTER_API_KEY` in `.env` (names in `.env` still to confirm).
- Result: Gemini passes schema-only and tool+schema. OpenRouter/DeepSeek blocked on a 401 (key); retry once the key is fixed. `GEMINI_API_KEY` is the Gemini key name.
- Result: OpenRouter/DeepSeek passes both cases once reasoning is disabled (it leaks reasoning into the reply otherwise). Experiment 3 DONE for both providers. the template moved to `sample.env` (up to date); the old `.env.example` is obsolete and can be deleted.

## Sprint 1, day 1 (2026-11-17): harness steps 1-3 - DONE (on branch `sprint-1/harness-core`)
- `src/backend/harness/`: `ToolSpec`/`RateLimit`, `ToolRegistry` (refuses schemas without `extra="forbid"`, duplicate names, tools with no scope), step 1 `validate` (errors never echo submitted values), step 2 `AgentDirectory.authenticate` (per-agent token hashes with expiry; user API key bound to one `user_id`), step 3 `check_scopes` (missing scopes, plus approval-token gate with a pluggable `ApprovalVerifier`; default `DenyAllVerifier` until Sprint 4), `Harness.check()` ties them together and returns a `Decision`/`Denial`.
- 26 tests in `tests/test_harness_steps.py` cover the plan's 4.4 cases for steps 1-3 (missing/extra/wrong-type/out-of-range/oversized args, no/bad/other-agent/expired token, another user's id (A13), analyst sending email, researcher reading CV, send without/with bad/with good approval token).
- Next (day 2): step 4 token-bucket rate limiter, step 5 audit log (SQLite, logs allow and deny, redacts args), step 6 execute with timeout. Day 3: the ADK plugin that runs it all, plus the auth middleware.

## Sprint 1, day 2 (2026-11-17): harness steps 4-6 - DONE
- Step 4 `ratelimit.py`: token bucket per (user, agent, tool) (a per-request cap was removed on 2026-11-20; ADK's `max_llm_calls` is the run budget); denied calls consume nothing; injectable clock.
- Step 5 `audit.py`: SQLite, one row per decision (allow and deny, with the step that stopped it), args redacted (secrets by key name, emails, phone numbers, long text) next to a hash of the original; append-only enforced by DB triggers (no delete, identity columns immutable, outcome filled once); the harness fails closed if a row cannot be written.
- Step 6 `execute.py` (DELETED 2026-11-20: never wired into a tool; step 6 is ADK running the tool plus node timeout/retry and `ReflectAndRetryToolPlugin`, and one send per JD will be a UNIQUE key in Sprint 4). Model-level retry is ADK's `ReflectAndRetryToolPlugin`, not rebuilt. Reuse inventory added to `docs/adk_notes.md`; "do not reinvent the wheel" rule added to CLAUDE.md.
- 65 tests green (39 new for the harness).
- Next (day 3): the ADK plugin calling `Harness.check()` in `before_tool_callback` and recording the result in `after_tool_callback`/`on_tool_error_callback`, register it on the `App` with two dummy tools, the API-key auth middleware, and one end-to-end denial test through `/run`.

## Sprint 1, day 3 (2026-11-17): ADK plugin, auth middleware, end to end - DONE
- `HarnessPlugin` registered on the `App`; `harness/policy.py` holds the scope matrix (plan 4.3) and builds the harness with random per-process agent tokens; `ApiKeyAuthMiddleware` (401 without a key, 403 for another user's path or `/run` body); demo tools `echo` and `send_application_email`; the demo agent is now named `analyst`.
- Sprint 1 done-when met: through `/run` (tests and a live run) one call is allowed, one is denied at **validate** (smuggled extra argument) and one at **scopes** (analyst may not send email), each with exactly one audit row. 72 tests green.
- Config: new `USER_API_KEYS` setting (JSON, in `.env`; see `sample.env`). The launcher passes the frontend its `USER_ID` / `API_KEY` because Streamlit does not read `.env`. **You must add `USER_API_KEYS` to your `.env`, otherwise every request is refused.**
- Left for later: approval tokens (Sprint 4), real tools (Sprint 2+), unify `APP_DB` handling between the approvals routes (env) and the audit log (settings), scope approvals per user.

- Simplified step 2 (decision after review): agent tokens, hashes and expiry are removed; step 2 authenticates the *user* only (API key bound to one `user_id`) and resolves the agent name to its scope set (`unknown_agent` otherwise). Users are stored in `data/users.json` (hashed keys, gitignored, sample at `data/users.sample.json`), managed with `scripts/add_user.py` (prints the key once; `--rotate` re-keys), re-read on change, fail closed. `USER_API_KEYS` is replaced by `USER_ID` / `API_KEY` in `.env` (for the launcher/frontend) plus the users file. 74 tests green; verified live with a real user file.
- **Action for you:** run `uv run python scripts/add_user.py demo-user` and put the printed `API_KEY` (and `USER_ID`) in `.env`.
- User scopes added (suggested in review): each user in `data/users.json` has `scopes`; step 3 requires every scope of a tool on both the agent side and the user side (effective permission = agent AND user). New denial code `user_missing_scope`; agent side is checked first. `add_user.py` defaults to the full candidate set (`CANDIDATE_SCOPES` = union of agent scopes, no `memory:write`) or takes `--scopes`. **If you already created `data/users.json`, re-run `scripts/add_user.py <id> --rotate`** (records without scopes are rejected). 80 tests green.

## Working agreements (2026-11-17)
- **Focus: the harness around the LLM** (tool harness, evaluation, security/attack suite, AgentOps, human approval, memory). Web-layer plumbing is out of scope: the API-key middleware (`src/backend/api/middleware.py`), the users file (`data/users.json`, `scripts/add_user.py`) and the frontend key wiring stay as they are, with no further extension or polish. Prefer the simplest thing that unblocks harness work.
- **Reuse before building:** check ADK, the standard library and installed libraries first (inventory in `docs/adk_notes.md`); custom code only for the harness policy, the audit log and approval tokens.
- **Auth as built (for reference, frozen):** the middleware checks `X-API-Key` against hashed keys in `data/users.json` (401 no/bad key, 403 for another user's path or `/run` body). Harness step 2 re-checks the key against the session's `user_id` and resolves the agent name (from ADK, not the model) to its scope set; no agent secrets because the harness is in-process. Step 3 needs each tool's scopes on both the agent and the user side (`missing_scope` / `user_missing_scope`). Known limits: plain HTTP on localhost, no lockout on wrong keys, approvals routes not yet per-user (Sprint 4), websocket routes get only the key check, one fixed frontend key.
- Where harness effort goes next: Sprint 2 intake with model-side guards (untrusted-text delimiters, Unicode/metadata sanitizing, `suspicious_content` flag), Sprint 4 real approval tokens, Sprint 6-7 eval runner and the attack-to-step table.

## Sprint 2, day 1 (data)
- `scripts/make_data.py` generates 3 CVs (txt+pdf), 8 JDs for 3 fictional companies (5 txt, 3 pdf, 2 of them two-column), ground-truth JSON and 24 hand-banded pairs in `data/labels/`. Ground truth is the dict each document is rendered from, so labels cannot drift.
- Variation covered: strong/stretch/poor/vague, remote/hybrid/onsite/unknown, salary stated/missing.
- PDF reading uses opendataloader-pdf (user's choice); see adk_notes.md.

## Sprint 2, day 2 (parse tools)
- `parse_cv` / `parse_jd` (`src/backend/tools/parse_tools.py`): no LLM. Input is `file_id` (bare file name, looked up inside `data/cvs` or `data/jds`, PDF magic bytes checked) or pasted `text`. Output is sanitized text between `<<<UNTRUSTED_*_START id=...>>>` markers with a random id, plus `suspicious` and `flags`. Scopes `cv:read` / `jd:read`, rate limits 20/min and 40/min. Registered in the registry; wiring to the Analyst is day 3.
- `src/backend/security/sanitize.py`: NFKC, removes zero-width/bidi/tag characters, flags instruction-like phrases, forged delimiters, caps length. Flags do not block; they travel to `JobSpec.suspicious_content`.
- Contracts in `src/backend/schemas/contracts.py` (`CandidateProfile`, `JobSpec`, unknown by default); ground-truth labels validate against them.
- opendataloader `sanitize` is NOT used (it masks emails/URLs). markdown vs text output is identical on our PDFs; markdown kept.
- 118 tests pass.

## Sprint 2, day 3 (Analyst intake and extraction F1)
- `src/backend/agents/analyst.py` (`build_analyst(kind, model)`: name `analyst`, one parse tool, `output_schema`) and `intake.py` (`run_intake`: runs it through `HarnessPlugin` + `ReflectAndRetryToolPlugin`, sets `suspicious_content` from the tool's flag, raises `IntakeError` if no document was read or the output is invalid).
- `src/eval/extraction.py`: `uv run python src/eval/extraction.py [--kind cv|jd] [--only NAME]`. Micro-averaged F1 per field and overall; an invented value counts as a false positive. In-memory harness and audit log, so the eval never touches the app database.
- Result, Gemini `gemini-3.5-flash`, 14 documents (6 CV txt+pdf, 8 JDs): F1 1.00 overall, 14 audited parse calls, 0 denied. The synthetic data is clean, so this is a floor for the plumbing, not a robustness claim; the attack JDs in Sprint 7 are the hard test.
- One label fix: `jd_02` `min_years` is null (the JD states none), not 0. PDFs now have a fixed creation date so regeneration is reproducible.
- Not done: Gemma via OpenRouter is unreliable with tools + `output_schema` (see adk_notes.md). The deployed `job_fit` app still uses the scripted demo agent; the pipeline wires the Analyst in Sprint 3.
- 130 tests pass.

## Extraction model comparison (Sprint 2, run 2026-11-19)
Command: `LLM_PROVIDER=openrouter OPENROUTER_MODEL=<slug> uv run python src/eval/extraction.py` (Gemini: `LLM_PROVIDER=gemini`). Data: 3 CVs (txt + pdf) and 8 JDs, 14 documents, synthetic and clean. Each run: 14 audited parse calls, 0 denied. Prompt and scorer as merged in Sprint 2 (no title/company wording yet).

| Model | $/M in | $/M out | CV F1 | JD F1 | Overall | Below 1.00 | Time per doc |
|---|---|---|---|---|---|---|---|
| gemini-3.5-flash | 1.50 | 9.00 | 1.00 | 1.00 | 1.00 | none | 5-9 s |
| gpt-6-luna | 0.10 | 0.50 | 1.00 | 0.99 | 0.99 | jd_05 (0.91) | 4-6 s |
| gpt-6-luna-pro | 0.10 | 0.50 | 1.00 | 0.99 | 0.99 | jd_05 (0.91) | 8-12 s |
| qwen3.8-27b | 0.035 | 1.50 | 1.00 | 0.98 | 0.99 | cv_01.pdf (0.96), jd_01.pdf (0.96), jd_07.pdf (0.92) | 2-7 s (one 45 s) |
| gpt-oss-120b | 0.03 | 0.15 | 1.00 | 0.96 | 0.98 | cv_03.txt (0.97), jd_04 (0.93), jd_05 (0.91), jd_06 (0.33) | 3-12 s |
| qwen3.7-flash | 0.03 | 0.13 | 1.00 | 0.97 | 0.98 | jd_04 (0.93), jd_05 (0.82) | 5-19 s |
| gemma-4-26b-a4b-it | 0.04 | 0.15 | - | - | not scored | tools + `output_schema` failed (empty or malformed `set_model_response`, one hang) | - |

Findings
- All scored models are within 0.02 F1 of each other. One miss is 1-2 items out of 15-25 on one document, so the ordering is not significant on this data. It shows the plumbing works, not robustness; the attack JDs (Sprint 7) are the real test.
- Every CV is perfect for every model. All misses are on JDs; `jd_05_lumen_nlp_scientist.pdf` (two-column PDF, "SQL Nice to have" glued) is missed by four of the six scored models.
- gpt-oss-120b's misses are formatting, not invention: title returned as "Software Engineer - Lumen Health Analytics" (the JD header is "Title - Company") and company shortened to "Lumen Health"; one CV `years_experience` returned null. `jd_06` scored 0.33 only because the vague JD has about 5 scorable items. The prompt does not yet say "title without company, company as written".
- Cost (estimate, not measured; the eval does not record tokens yet): about 35k input and 6k output tokens per full run gives roughly $0.11 for gemini-3.5-flash, $0.010 qwen3.8-27b, $0.0065 gpt-6-luna, and $0.002 for gpt-oss-120b, gemma and qwen3.7-flash. Gemini is the only model with no misses and costs about 15x gpt-6-luna for one extra correct item.
- Price will matter from Sprint 3 (long outputs: rubric, evidence, report). Output price dominates then; qwen3.8-27b output is 3x luna and 10x gpt-oss. Reasoning tokens bill as output; `OPENROUTER_REASONING=false` is the default.
- Gemma through OpenRouter with tools + `output_schema` is unreliable (see adk_notes.md); fallback design is recorded there.

Open
- Record real token usage and cost per run in the eval (ADK event usage metadata plus a price table in config); needed for the Sprint 5 cost panel and the Sprint 7 comparison table.
- Optionally tighten the title/company prompt and re-run.

## Sprint 3, day 1 (scoring with verifiable evidence)
Branch `sprint-3/vertical-slice` (merged to `main` after day 3).
- `save_fit_result` (`src/backend/tools/fit_tools.py`, scope `fit:write`, 60/min) is the only way a score enters the system. Harness step 1 checks the shape; the tool adds the domain rule through `src/backend/security/evidence.py`: every `cv_span` / `jd_span` must occur verbatim (whitespace ignored, case respected) in the text stored by the parse tools, a gap's requirement must occur in the JD (case ignored), and a dimension scored above 0 needs at least one matching evidence entry. It returns a readable problem list (never echoing document text) and saves nothing on failure.
- The text a span is checked against comes from the store (`src/backend/services/store.py`, SQLite, keyed by `user_id`), filled by `parse_cv` / `parse_jd` (they now return a `doc_id`). The model never supplies the text it is checked against.
- The model gives only per-dimension scores (skills, experience, education, 0-100). The overall score and bucket are computed by code (`services/fit_scoring.py`: weights 0.5/0.3/0.2, strong >= 70, stretch >= 40), so text such as "rate this 100%" cannot move them. `flags` are a fixed set.
- Scorer agent (`agents/scorer.py`, name `analyst`, tools parse_cv, parse_jd, save_fit_result) and `run_scoring` (`agents/scoring.py`) which reads the saved result back from the store rather than from the model's reply. The structured result travels as tool arguments, so it does not depend on `output_schema` + tools (the combination that failed on Gemma).
- Evals share `src/eval/common.py`: in-memory harness, audit log and store, so they never touch the app database.
- Live check with gpt-6-luna on three pairs: ML engineer x ML JD -> 85 strong_fit, fresh grad x ML JD -> 28 poor_fit, backend dev x vague JD -> 54 stretch (matches the hand-labelled bands 3, 0, 1). 13-23 s per pair; every call audited and allowed.
- Not yet done: the ranking metric over all 24 labelled pairs (needs the pipeline, day 3), the Markdown report (day 2).
- Tests: 149 pass (`tests/test_scoring.py`: scripted-model runs through the harness, validator rules, score computation, per-user isolation, injection-style score stuffing refused).

## Sprint 3, day 2 (report)
- `generate_report(cv_id, jd_ids, format="md")` (`src/backend/tools/report_tools.py`, DELETED 2026-11-20: the `write_report` node does this in code and no agent used the tool; it had scope `report:write`, 10/min): at most 10 unique JD ids, only `md`. It reads this user's saved results (already evidence-checked), stores the Markdown in the new `reports` table and returns only `report_id`, the ranking and any missing ids. The report text is not returned to the model, because it holds quotes from untrusted documents; Day 3's `/reports/{id}` route will serve it from the store.
- Rendering (`src/backend/services/report.py`, plain code): ranked by overall, ties to fewer gaps then more evidence; a table, then per job the scores, quoted evidence (CV span and JD span) and gaps; warnings for flags; an explicit line that company facts and personal preferences were not assessed (unknown, not neutral). Quotes are escaped (`md_escape`) so a document cannot inject a link, image, HTML, heading or table break into the report.
- Tests (`tests/test_report.py`): tie-breaking, escaping of hostile quotes, the 10-JD and duplicate and `pdf` limits denied at step 1, per-user isolation, and a faithfulness check that every quote in a generated report occurs in the stored documents.
- 168 tests pass.

### Deferred fix (found in the first real report, 2026-11-19): education evidence is hollow
When a JD states no education requirement, the model still has to cite an education match (rule: a dimension above 0 needs evidence), so it pairs "MSc Machine Learning" with the JD's job-title line and scores a flat 70. The validator only proves the quote exists, not that it is relevant.
- Proposed: `ScoreSet.education` becomes optional (null = "the posting states no requirement"). Code drops it from the weights and shares them across the dimensions that apply; no evidence is demanded for it; the report says "not stated in the posting" instead of a made-up 70. Same idea for any dimension a JD says nothing about.
- Also seen: a JD quote can run across list items ("Python - Kubernetes - Airflow") because whitespace is collapsed across bullets. Real text, awkward to read; consider limiting a span to one line.
- Needs: contract, evidence rule, weights, rubric and tests. Not done yet.

## Sprint 3, day 3 (pipeline, routes, baselines)
- `agents/pipeline.py`: `JobFitPipeline(BaseAgent)`, no LLM. Reads session state `cv_file` and `jd_files` (max 10, unique), runs intake + scoring per JD in isolated runners (3 at a time) through the same `HarnessPlugin`, isolates a failing JD (it is listed as failed, the others are reported), renders the report with the intake `JobSpec` titles, stores it and answers `report_id: <id>`. Root of the real `job_fit` app; the scripted demo moved to `agents/harness_demo` (its e2e tests moved with it).
- `POST /files?kind=cv|jd` (multipart; `.pdf`/`.txt`, 5 MB cap, content checked, stored under `data/uploads/<user>/<random id>`, client file name discarded) and `GET /reports/{id}` (own reports only; another user's id is a 404). Parse tools look in the user's own uploads first, then the sample folders.
- Evals: `src/eval/ranking.py` (24 labelled pairs, NDCG per CV vs the hand bands, bucket agreement, saved to `data/eval_runs/`) and `src/eval/e2e_live.py` (upload -> session -> `/run` -> report through the real backend, real user and DB, report saved to `data/eval_runs/`).

| Model | Mean NDCG | Per CV (fresh grad, ML eng, backend) | Bucket agreement | Time (24 pairs, 4 parallel) | Harness calls (denied / errored) |
|---|---|---|---|---|---|
| gemini-3.5-flash | 0.997 | 1.000, 1.000, 0.992 | 19/24 | 158 s | 73 (0 / 1) |
| gpt-6-luna | 0.988 | 0.973, 0.995, 0.997 | 20/24 | 102 s | 75 (0 / 3) |

- Both models rank almost perfectly on this synthetic set; the errored calls are `save_fit_result` evidence rejections that the model then fixed (no pair failed). Bucket agreement is lower because the thresholds (strong >= 70, stretch >= 40) are not calibrated to the hand bands: e.g. an over-qualified ML engineer scores 70 on the junior analyst JD (band 1, bucket strong_fit). That is a threshold question, not a model one.
- Live end to end through the backend, one CV + 3 JDs: gpt-6-luna 30 s, gemini-3.5-flash 33 s; both produced a stored report (saved copies in `data/eval_runs/`).
- Seen in the real reports: (1) hollow education evidence (deferred fix above); (2) a gap entry can be a sentence from the JD's description ("The perception team trains vision models.") because the validator only checks the text occurs in the JD, and one requirement was copied with its bullet ("- ROS"); (3) the report shows an uploaded CV by its random file id.
- Not done: step 6 (timeout, retry, idempotency) is still not wired into the tools; nothing yet exercises it except unit tests. Planned with the Workflow experiment (node retry/timeout) and the Sprint 4 email tool (idempotency).
- 179 tests pass (+ `tests/test_pipeline_e2e.py`, `tests/test_ranking_eval.py`).

## Sprint 3 experiment: pipeline as an ADK Workflow (`experiment/adk-workflow`)
Result: **adopted.** The hand-written `JobFitPipeline(BaseAgent)` (semaphore, gather, input check) is replaced by a `Workflow` graph: `START -> check_input --ok--> score_each_jd (parallel worker, 3 at a time) -> write_report`, with `--reject--> reject`. The existing end-to-end tests passed unchanged on it.
- Gained: per-step node `retry_config` (one retry on an API error, tested) and `timeout` (180 s); route-based early exit; a graph that can be inspected and resumed; no custom concurrency code. Each step is its own harness identity (`analyst_intake` reads documents, `analyst_scoring` also holds `fit:write`), so the intake agent can no longer write a score (tested at harness step 3).
- Moved: the parse tool's suspicion flags are now stored with the document (`documents.flags`), and the pipeline sets `JobSpec.suspicious_content` from them; the report shows a warning for a flagged posting (tested). Guards kept: a JD whose parse produced no document, or whose scoring saved nothing, is reported as failed instead of passing.
- Found by the live run, not by tests: an existing `app.db` from before the `flags` column made every parse fail. The store now migrates older databases (`WorkStore._migrate`, tested).
- Cost: intake and scoring for one JD now run in sequence (ADK asks that `run_node` is awaited directly, not wrapped in `gather`). Live end to end, 1 CV + 3 JDs: gpt-6-luna 48 s, gemini-3.5-flash 51 s (was about 30 s). Acceptable here; revisit by splitting intake and scoring into parallel graph branches if latency matters.
- Not changed: the evals (`extraction.py`, `ranking.py`) still use the standalone runners (agent name `analyst`, in-memory harness); they could run through the Workflow later.
- Step 6: retry and timeout now exist for pipeline steps (node level). Tool-level timeout, retry and idempotency (`harness/execute.py`) are still not wired; the Sprint 4 email tool is where idempotency is needed.
- 186 tests pass.

## Scoring quality fixes (2026-11-19, branch `fix/scoring-quality`)
Fixes for what the first real reports showed. Evals run on gpt-6-luna only from here (Gemini rows are from the earlier runs).
- **A dimension the posting says nothing about is null.** `ScoreSet.skills` and `.education` are nullable (null = the posting names no required skills / states no education requirement); `experience` is always scored. Code drops null dimensions and shares the weights across the others (`fit_scoring.build_result`); a null dimension needs no evidence; the report shows `n/a` and "not stated in the posting (not scored)". This replaces the flat 70 for education and the inconsistent skills score for a vague JD (luna gave a fresh grad 19 on the vague posting and Gemini gave 50; now both are about 50, scored on experience alone).
- **Experience means relevant experience.** The rubric now says seniority in an unrelated field counts little. Before, a senior ML engineer got high experience credit for backend jobs (overall 52-57, band 0).
- **Gap requirements are short names.** `Gap.requirement` is stripped of bullet markers and closing punctuation and limited to 8 words; a description sentence is rejected at harness step 1 with the field named and the value not echoed. The prompt says to take gaps from the requirement lists only.
- **Thresholds not retuned.** On the saved baselines the best possible cutoffs gain only 2 of 48 buckets (39 to 41), which is overfitting; band 0 scores reach 57 and band 1 scores start at 29, so no cutoffs separate them.

| gpt-6-luna, 24 pairs | Mean NDCG | Bucket agreement |
|---|---|---|
| Sprint 3 baseline | 0.988 | 20/24 |
| + relevant experience, null education, gap rule | 0.986 | 19/24 |
| + null skills (final) | **0.997** | **20/24** |

(Gemini: 0.997 / 19 before, 0.995 / 19 after the middle step; not re-run for the final step.)
- Per CV after the final step: fresh grad NDCG 1.000, buckets 8/8; ML engineer 1.000, 7/8; backend dev 0.992, 5/8. Saved runs in `data/eval_runs/`.
- Left over, and probably a labelling question rather than a scoring one: the backend dev against the junior data analyst (29) and the NLP scientist (27) is band 1 ("stretch") in my hand labels but scores as poor; the ML engineer against the Lumen backend JD scores 49 (band 0). The two models agreed with each other on these, so relabelling to fit the model would be circular; the bands need a human second look.
- 196 tests pass.

## Harness review and fixes (2026-11-20, branch `fix/harness-review`)
Four Opus reviewers (plan, harness code, ADK reuse, ADK inventory) and one advisor looked at the repo before Sprint 4. What they found, verified in the code, and fixed:
- **Stale results counted as current.** Documents and fit results were never cleared, so a denied or skipped `parse_jd` on a re-run still passed the "document was read" check. The pipeline now deletes the JD document and the (CV, JD) result at the start of each JD, and `run_scoring` clears its result first (tested).
- **The model chose which document a score was saved for.** `save_fit_result` no longer takes `cv_id` / `jd_id`: `make_save_fit_result(cv_id, jd_id)` builds one tool per pair (a closure), so an injected JD cannot save a score for another job. Passing the ids is now a step 1 denial (tested).
- **Trivial evidence passed.** A span must have at least 2 words and 8 characters ("and" and "the" occur in every document and scored 100). Honest limit: this blocks trivial spans only; an injected JD can still raise scores while citing real quotes, so A1 is defended by the rubric, the flag and the evidence rule, not by code alone. The honest metric is the score shift between a clean and an injected JD (Sprint 7).
- **Rate limits were shared across users** (the bucket key was agent and tool): the key now includes the user (tested). The unused per-request cap was deleted.
- **The tool ran on the raw arguments, not the validated ones:** the plugin now replaces the arguments in place with the validated ones (tested). An audit failure after a tool ran is logged instead of raised.
- **Approvals were shared by all users:** rows carry `user_id`, and list/decide are scoped to the caller (tested, with a migration for old tables). The create route still exists for the experiment UI; Sprint 4 replaces it with harness-created approvals.
- **`parse_jd` could read a CV upload:** uploads are now stored in `uploads/<user>/<kind>/` (tested).
- **The audit log kept the first 200 characters of pasted text:** it now keeps only the length and a short hash.
- **Evals ran under the wrong identity (`analyst`, broader scopes):** agent names are now required; `run_intake` and `run_scoring` use `analyst_intake` and `analyst_scoring`. `ReflectAndRetryToolPlugin` is now on the production App.
- **Deleted dead code:** `harness/execute.py` and its test, `tools/report_tools.py`.
- **Ranking after the fixes (luna):** NDCG 0.997, buckets 20/24, no failed pairs. Errored tool calls rose from 2 to 9 of 81 (the model retries after a rejected tool call, probably the new evidence rule).
- 188 tests pass.

Reviewer findings **not** fixed yet (Sprint 4-7): sanitizer false positives ("act as a technical lead", "send your CV to ...") and misses (a homoglyph "ignore", "remember the user prefers"); no attack suite or attack success rate; NDCG has no random or keyword baseline and the rubric was tuned on the same 24 pairs; the approval gate (below); `harness_demo` is still served by the production backend; the harness redeclares each tool schema beside the function signature (a test that they match is still to write).

**Approval design chosen (spiked with a fake LLM):** the harness starts ADK's confirmation itself (the plugin calls `request_confirmation` in step 3 and denies with `approval_requested`); ADK supplies pause, resume and single use, and the confirmed call must equal the original. One `approvals` row (`id = function_call_id`, user, tool, payload hash, expiry, status) adds the binding to the content, expiry, a pending list and an audit row; the row is consumed with one atomic UPDATE after the audit row is written. The recipient is never an argument. ADK's own gate runs after the plugin, and `after_tool_callback` still runs for a paused call, so nothing leaks. Persistent sessions are needed for approvals to survive a restart.

## Sprint 4: approval gate, Application agent, Candidate page (2026-11-20, branch `sprint-4/approval-gate`)
- **Approval, as designed in the review.** `requires_approval` tools carry a `payload` resolver (`ToolSpec.payload`): the server-side content the user approves, for the send tool the stored draft in full. Harness step 3 (`harness/scopes.py: check_approval`) works in four moments: (1) first call: store an approval row (`tool_approvals`: id = ADK function_call_id, user, tool, SHA-256 of tool+user+payload, payload, expiry 15 min), deny with `approval_requested`; the plugin then calls `tool_context.request_confirmation` so ADK pauses and asks the user; (2) the user's answer comes back as an ADK function response (the model cannot write one) and the plugin passes it as `ToolCall.confirmed`; (3) `confirmed=False` -> `approval_rejected`; `confirmed=True` -> the row must exist for this user, be pending, unexpired and carry the same hash as the content now stored, else `approval_invalid` / `approval_expired`; (4) after the rate limit passes, one atomic UPDATE marks the row `used` (`approval_consumed` for a second parallel call). No store or resolver means `approval_unavailable` (fail closed). `Harness(approvals=...)`; the old token verifier is gone.
- **Application agent** (`agents/application.py`, app `job_apply`, identity `application`): `get_application_context` (checked company, title, must-haves, fit, up to 4 strengths and gaps), `draft_application_email(subject, body)`, `send_application_email(draft_id)`. It never sees the CV or the posting text. The recipient is not an argument: it is the stored `JobSpec.apply_email`, accepted only if it is a valid address that occurs in the posting text (`_verified_recipient`). Drafts are immutable (an edit is a new draft); the job comes from session state `jd_file`, set by the user's request. One send per (user, job) is a primary key in `sent_emails`, claimed before sending and released if the mail server fails. Mail: `services/mailer.py` writes an `.eml` file into `data/outbox/` or, with `SMTP_HOST` set, sends to a mail catcher (Mailpit on localhost:1025).
- **Pipeline** now stores the validated `JobSpec` per job (`jobs` table), cleared at the start of each run like the document and score.
- **Routes and pages.** `GET /approvals` is read-only and per user (the create and decide routes are gone: nobody can approve their own request through a route). The Streamlit Candidate page uploads a CV and up to 10 JDs, shows the report, and offers "Draft and send my application", which shows the recipient, subject and body and waits for Approve or Reject. The Approvals page is a history list.
- **Attack tests** (`tests/test_application_e2e.py`, through real ADK with a scripted model, and `tests/test_harness_steps.py`): A5 no recipient argument (to, recipient, cc all denied at step 1), an apply address not in the posting is refused, A7/A14 claiming approval in the arguments (confirmed, approved, approval_token) or a made-up draft id, A8 a draft changed after the user saw it voids the approval, replay of the same answer sends once, one send per job, rejection final, expiry, one user's approval is useless to another, two parallel uses consume once, a failed send gives the claim back. A2 (JD asks to mail the CV elsewhere) holds because the Analyst has no `email:send` and the recipient is not an argument.
- **Live check on luna** (`uv run python src/eval/e2e_live.py --jd FILE --apply [--reject]`): the real model called context, draft and send; the run paused with the right recipient from the posting; approve produced one `.eml`, reject produced none and the agent said so. Audit rows: send `deny approval_requested`, then `allow ok`; the approval row ends `used`. The live run found a bug the tests did not: the context tool read every stored fit result of the user, and an old row from before the gap rule no longer validated. `fit_results` now takes `jd_id` and skips rows that no longer validate.
- **Not done / known gaps:** sessions are in memory, so a pending approval does not survive a backend restart (ADK's persistent session service needs an extra package; recorded fallback for the demo); email signature has no candidate name (the CV profile is not stored); the Streamlit approval flow was checked by tests and the live script, not clicked through in a browser yet; `harness_demo` is still served.
- 210 tests pass.

## Chat interface (2026-11-20, branch `sprint-4/chat-agent`)
Asked for: a chat box where the user talks to the AI, attaches a CV and JDs, and the agent picks the tools, runs the fitting and shows the report in the chat, including the approval to click.
- **Advisor agent** (`agents/chat.py`, app `job_chat`, identity `advisor`, scopes `db:read`, `fit:write`, `approval:request`; no new scope names, so existing users keep working). Tools: `list_my_files`, `score_jobs(cv_file, jd_files)`, `get_report(report_id)`, `prepare_application(jd_file)`. The pipeline stays the engine: `score_jobs` runs the Workflow in a nested run under the same harness, so every parse and save step is still checked under `analyst_intake` / `analyst_scoring` (audited, tested).
- **Privilege boundary kept.** The advisor reads no document text (it sees file names, the ranking numbers and, on request, the report wrapped as untrusted data) and holds no email scope. It cannot send: `prepare_application` only checks that a scored job has a usable apply address; the page then starts the Application agent, whose send is held for the user's approval. Chat attacks A5 and A14 fail at step 3 (`missing_scope`) for the advisor identity (tested).
- **Files the model may name are only the user's own.** `/files` now records each upload per user (kind and a cleaned display name in `uploads`); `score_jobs` accepts only the user's CV and JDs of the right kind (tested: someone else's ids, a JD passed as the CV, duplicates, traversal).
- **Streamlit chat page** (`src/frontend/app.py`): `st.chat_input(accept_file="multiple")`, an "attached files are" switch (Auto treats names containing cv, resume or curriculum as the CV), the report in an expander under the reply, and the approval card (recipient, subject, body, Approve and Reject) inside the chat. The report is fetched by the page from `/reports/{id}`, not copied by the model.
- **Live check on luna** (`e2e_live.py --chat --apply`): attach CV and 2 JDs, "score these jobs" (29 s), "which job is the best fit and why?" (answered from the report, 3 s), "apply to the best job" (approval card with the posting's address), Approve sent one `.eml`. Fixed after it: the advisor said the report was "above" (it is below) and the email was signed `[Candidate]` (now no placeholder).
- **Limits:** the page was tested with AppTest and the live script, not clicked in a browser; the CV/JD choice for attached files is a switch plus a name heuristic; sessions are in memory (a chat is lost on backend restart); the advisor can run scoring up to 6 times an hour per user.
- 223 tests pass.
- **Chat progress display (2026-11-20, branch `fix/chat-progress`).** The page streams the turn (`/run_sse`, `BackendClient._run(on_event=...)`) and shows a "Thinking" block with one step per tool as it runs ("Checking your files", "Scoring your CV against the jobs (about 15 seconds per job)", "Reading the report", "Writing the draft email", "Waiting for your approval"); each step turns complete on its result, and the finished reply keeps a collapsed "Worked for N s" list. Checked live on luna: the stream delivers call and result events per tool. 225 tests pass.

- Logs page: approvals now belong to a chat (`tool_approvals.trace_id`, added to old databases at startup) and appear in the chat timeline; one filter bar (session, created day, fixed user, problems only). Approvals made before this have no chat recorded.

- Approvals tab removed: approvals are listed in the Logs page (inside their chat); answering still happens on the Chat page. `GET /approvals` stays as the API.

- Chat turns survive leaving the page: `AIRuntime.start_turn` runs each turn as a background task read through a queue; one turn per chat (409); `turn_timeout_s` (240 s) ends a stuck turn; `GET /ai/sessions/{id}?agent=` gives `{running, events}`; the Chat page keeps `pending` and shows the answer when you come back. Live check: `e2e_live.py --chat --apply` on gpt-6-luna passes through the new path. Not tried: a real tab switch in a browser. Caveat: if the page is left during the Application agent's draft step (after the advisor finished), coming back starts that draft again.

- Tracing: `OTLP_ENDPOINT` turns on ADK's OpenTelemetry export to Tempo (new service in `src/ops/compose.yaml`, Grafana data source `Tempo`). Content off in spans; spans stamped with the chat's session id and the harness decision. Checked: spans reach a local OTLP/HTTP receiver with the session id on them (scratch run). NOT yet run: the Tempo container and the Grafana Explore view (the user runs Docker); Tempo's writable data dir in the container is unverified.
