# Runtime architecture: findings from reading the code

Candidate Job-Fit Advisor, first read at commit `dc2d371` (2026-11-22, after the Advisor became the orchestrator) and brought up to date on 2026-11-24 (scoring v2, chat list, Tavily search, next-step buttons). This file records what the code
does today, with the file that proves each point. The design intent is in
[docs/plan.md](../docs/plan.md); where the two differ, the plan's "Changes since" list wins and this
file describes the implementation. The diagrams that go with it are in
[docs/diagrams/](../docs/diagrams/README.md) (see "Diagram" at the end).

## 1. The system in one paragraph

A candidate chats with an **Advisor** agent through a web page (Streamlit, or the new Next.js app "Fitwise"; section 2). The Advisor can score a CV
against job postings (a deterministic ADK `Workflow` that calls two Analyst agents), research a
company, remember facts about the user, and prepare a job application. A second agent drafts and, only
after the user's approval, sends the application email. Every tool call of every agent passes one
**Tool Harness**. The course goal is that harness and the evidence around it (tests, attack suite,
audit log, traces, approvals, memory); job matching is the vehicle.

## 2. Components (12, as in the diagram)

| Component | What it is | Where |
|---|---|---|
| Web UI (two, one runs) | The candidate's browser page: Chat (a new chat, the ten latest chats named by creation time, next-step buttons under the latest reply, the approval card), Logs and Memory. **Streamlit** (port 8501, the previous default, selectable with `--frontend streamlit`) holds the API key and talks to the backend through one HTTP client. **Next.js "Fitwise"** (`frontend-js/`, port 8502, `deploy.py`, the default since 2026-12-05) is a backend-for-frontend: pages are server components and the browser calls only fixed route handlers; one server-only module holds the key; every POST/DELETE needs the same origin plus an `X-Requested-With` header; `proxy.ts` refuses a non-loopback Host and sets a nonce CSP; the backend's SSE stream is passed through. Neither imports backend code | [frontend/client.py](frontend/client.py), [frontend/Chat.py](frontend/Chat.py), [frontend-js/src/lib/server/backend.ts](frontend-js/src/lib/server/backend.ts), [frontend-js/src/lib/server/guard.ts](frontend-js/src/lib/server/guard.ts), [frontend-js/src/proxy.ts](frontend-js/src/proxy.ts) |
| Backend API | Our own FastAPI app (`/ai`, `/files`, `/reports`, `/approvals`, `/logs`, `/memory`, `/healthz`, `/readyz`, `/metrics`); API-key middleware; a chat turn runs as a background task with a timeout | [backend/app.py](backend/app.py), [backend/api/middleware.py](backend/api/middleware.py), [backend/api/ai.py](backend/api/ai.py) |
| Advisor agent | The orchestrator: the only agent that talks to the user. Tools: list files, `score_jobs`, `get_report`, `memory_read`, `prepare_application`, `suggest_next_steps`, `remember`, `recall`; sub-agents: the Research agent (`researcher`) and the Application agent (`job_application`) | [backend/agents/advisor/](backend/agents/advisor/) |
| Application agent | LLM sub-agent of the Advisor for one prepared job; drafts and sends the email (the send waits for the user's approval, answered in the same chat) | [backend/agents/job_application/](backend/agents/job_application/), [backend/tools/application_tools.py](backend/tools/application_tools.py) |
| Tool Harness | One ADK plugin on each `App`; the logic is plain Python and runs without an LLM | [backend/adk_plugins/harness_plugin.py](backend/adk_plugins/harness_plugin.py), [backend/harness/core.py](backend/harness/core.py) |
| Scoring pipeline | ADK `Workflow`: check input, read each posting (`analyst_intake` fills `JobSpec`: levels, minimum years, core requirements; the job is stored first), score it (`analyst_scoring` submits skills 0-4, education and dated periods through `save_fit_result`), write the report. Code, not the model, computes experience from the periods, applies the core-requirement cap, the weights, the bucket and the ranking (section 6a) | [backend/agents/workflow/pipeline.py](backend/agents/workflow/pipeline.py) |
| app.db | SQLite (SQLModel): append-only audit log, approvals, documents, scores, reports, drafts. Every table is defined once in `tables.py`; `database.py` opens the file with one set of rules (foreign keys on, write-ahead log, busy wait, STRICT tables, a layout version) and refuses a file made by another layout instead of changing it | [backend/services/tables.py](backend/services/tables.py), [backend/services/database.py](backend/services/database.py), [backend/harness/audit.py](backend/harness/audit.py), [backend/services/store.py](backend/services/store.py), [backend/services/approvals.py](backend/services/approvals.py) |
| sessions.db | SQLite: chat history (ADK `SqliteSessionService`), kept in its own file so ADK's schema never touches app.db | [backend/app.py](backend/app.py), [config.py](config.py) `session_db` |
| LLM provider | Gemini (native) or OpenRouter (LiteLLM), chosen in `settings.json`. Called by the Advisor, the Application agent, the Analyst steps of the scoring pipeline and the Research agent | [config.py](config.py) `build_llm` |
| Qdrant | Long-term notes about the user | [backend/services/vector_memory.py](backend/services/vector_memory.py) |
| Web and search | The Research agent runs two independent searches, Google (a Gemini search sub-agent, opaque to the harness) and Tavily (`web_search`, the official SDK, one audited harness call per query), plus `fetch_url` (https only). The Advisor refuses a snapshot unless both searches were called and says when one only returned errors (section 6b) | [backend/tools/research_tools.py](backend/tools/research_tools.py), [backend/tools/research_company_tool.py](backend/tools/research_company_tool.py) |
| SMTP | Mailpit in the demo; without `smtp_host` the message is written to an `.eml` file | [backend/services/mailer.py](backend/services/mailer.py) |

Not in that list on purpose: the Research agent (a sub-agent of the Advisor, covered by a card), the Logs and Memory
pages, Prometheus, Tempo, Grafana and the launcher.

## 3. Primary path

Streamlit UI, Backend API, Advisor agent, Tool Harness, Scoring pipeline, app.db.

1. The UI sends the message with `X-API-Key`. The API resolves the key to one user id (401 if
   unknown, 403 if the key is used for another user's id) and starts the turn.
2. The Advisor decides on a tool. ADK calls the harness plugin **before** the tool runs.
3. If the harness allows it, the tool runs. `score_jobs` runs the pipeline in its own nested run
   under the same plugin, so the Analyst steps are checked too, each under its own identity.
4. The report and fit results go to app.db, next to the audit row of every call; the Advisor
   answers from the report text. The Backend API writes the chat itself to sessions.db.

The Application agent and the Research agent are sub-agents of the Advisor: ADK shows each as a tool, runs it
inside the same chat, and its tool calls go through the same harness under its own name. External calls
(LLM, Qdrant, web, SMTP) all happen after an allow.

## 4. Trust boundaries

1. **Browser to backend.** Every route except `/healthz`, `/readyz`, `/metrics` and the docs needs
   a valid `X-API-Key`. The frontend never imports backend code or reads the database. In the Next.js
   app the browser never holds the key: it reaches the backend only through route handlers that each make one
   fixed backend call (ids checked with the backend's patterns, the agent set by the server, backend error text
   replaced by fixed sentences), reject a cross-origin POST/DELETE, and are served only to a loopback Host. A
   build check greps the browser bundles for the key. The approval card receives only to, subject and body of
   the draft; the payload hash and other users' data never reach the browser, and the user's answer is sent
   once and never retried. **Sign-in and public exposure (2026-12-05):** when `data/web_users.json` exists the
   app asks for a user name and password (`scripts/add_user.py NAME --web-login`; scrypt hashes). The server keeps
   each user's own API key beside the hash and adds that user's key to that user's backend calls, so what a signed-in
   user may do is exactly the backend's answer for that key (their scopes: a user without `email:send` is refused
   with `user_missing_scope`, visible in Logs). The browser holds only a signed, HttpOnly, SameSite=Strict session
   cookie (8 h, new secret every start); sign-in is throttled (5 wrong passwords per name and 30 in total per 5 min)
   and gives one fixed answer for an unknown name and a wrong password. `scripts/deploy.py --tunnel` opens
   cloudflared quick tunnels for the app, Grafana, Mailpit and Qdrant only; the app then accepts that one public
   host name besides loopback (`PUBLIC_HOSTS`, refused without a sign-in), and every other path needs a session.
   Grafana, Mailpit and Qdrant must already refuse a request without credentials (`compose.public.yaml`): the
   preflight stops the launch when one answers openly. The backend, Prometheus and SMTP are never tunnelled.
   Without the users file the app stays single-user and local. Not covered: a stolen session cookie stays valid
   until it expires (no server-side session list); the tunnel's own TLS and availability are Cloudflare's.
2. **Model output is untrusted.** Only the harness decides, in code. Agents have no secret; their
   identity is the agent name ADK reports, which selects a scope set in
   [backend/harness/policy.py](backend/harness/policy.py). A call needs its scope on the agent side
   **and** on the user side (`data/users.json`).
3. **Text from outside is data.** CVs, postings, web pages, reports and memory notes are delimited
   (`wrap_untrusted`) and sanitised before they reach a model
   ([backend/security/sanitize.py](backend/security/sanitize.py)).
4. **Side effects need the user.** Sending mail pauses for approval bound to the hash of the exact
   content, per user, with expiry, consumed once. The recipient comes from the stored apply email,
   never from the model.

## 5. Tool Harness

Six steps on every call ([backend/harness/core.py](backend/harness/core.py)): validate schema (and an
optional per-tool content check), authenticate, scopes then approval, rate limit, audit row, execute
(ADK). One audit row per decision; if the row cannot be written the call is refused (fail closed).
The plugin replaces the tool arguments with the validated ones, so what was checked is what runs.

## 6. Long-term memory

`remember(note, kind, quote)` and `recall(query)` are the only things the Advisor may write, under
scope `memory:note` (no agent holds `memory:write`). Step 1 refuses a note whose `quote` is not
text the user typed in this chat, and a note with a link, email or long number. Qdrant is filtered
by user id in code; embeddings are local (fastembed). The audit log keeps a fingerprint of the note,
not the text. Only the Memory page deletes. An empty `qdrant_url` turns the feature off.
Code: [backend/tools/memory_tools.py](backend/tools/memory_tools.py).

## 6a. Scoring (v2)

The scorer gives `AssessedScores(skills, education)` (skills judged 0-4 per must-have: a certificate
alone is a gap) and `periods` (start, end or "present", direct or adjacent relevance, a verbatim CV
quote). `save_fit_result` first runs the evidence check (every quote is verbatim in its document,
periods end after they start), then `build_result`: `services/experience.py` merges the periods
(overlaps count once, direct beats adjacent, adjacent counts at half, nothing after today) into
relevant years; experience is scored against the lowest level of the stored `JobSpec` (never a number
from the model; 40-60 when the posting states no minimum); a missing core requirement caps skills at 60
and the bucket at "stretch"; the weights are skills 0.5, experience 0.3, education 0.2 with empty
dimensions dropped; buckets are 70+ strong, 40+ stretch. Code:
[backend/services/fit_scoring.py](backend/services/fit_scoring.py),
[backend/services/experience.py](backend/services/experience.py),
[backend/security/evidence.py](backend/security/evidence.py). Diagram:
[docs/diagrams/workflow-fit-scoring.html](../docs/diagrams/workflow-fit-scoring.html).

## 6b. Research and next-step buttons

- **Research.** The Advisor calls `researcher` with a company name only. It never sees the CV. Its
  snapshot (`CompanySnapshot`) holds facts with a source, a date, a `kind` (company_stated,
  third_party, company_db) and a topic. `agents/researcher/guard.py` reads the turn's events: a search
  never called refuses the snapshot (`research_incomplete`); a search that only returned errors adds
  `searches_failed`, which the Advisor must report. Search results are wrapped as untrusted data.
  Not done: checking each fact's source against the URLs the searches returned.
- **Next-step buttons.** `suggest_next_steps` (scope `chat:suggest`, Advisor only) returns up to three
  `{label, query}` pairs, checked by the harness (no link, email address or long number). The Chat page
  shows them under the latest reply; a click sends the query as a normal message. A message that
  exactly matches an offered query is left out of what counts as the user's own words
  (`adk_plugins/harness_plugin.py` `_user_text`), so a clicked button can never back a long-term note.

## 7. Configuration

[config.py](config.py): `settings.json` is the source of truth with no defaults in code; `.env`
holds only secrets plus `USER_ID`; precedence is real env var, `.env`, `settings.json`. Limits and
per-tool rate limits are in `settings.json` too. `uv run python -m src.config` lists each value and
where it came from.

## 8. Running and checking it

[deployment/](deployment/) holds the launcher, user setup and the Docker stack. `scripts/deploy.py`
runs a preflight (settings, user and scopes, model key, free ports, Docker services), waits for
`GET /readyz` (databases writable, agents served, memory loaded), and with `--smoke` uses the stack
once. Required checks stop start-up; observability services only warn. `--frontend streamlit|next|next-dev`
chooses the page (`next` needs `npm ci && npm run build` in `frontend-js/` once; preflight checks Node and the
build only for the frontend that starts). Frontend checks: `npm run lint`, `npm run typecheck`, `npm test`.
Contract fixtures (`tests/fixtures/events`, `tests/fixtures/api`) are written from real backend runs and read by
both the Python client and the TypeScript code, so the two frontends and the backend cannot drift unnoticed.

## 9. Evidence that exists

- Tests: `uv run pytest` (570 on 2026-12-03), including harness steps without an LLM; the Next.js app has
  413 tests (unit, route handlers with CSRF and key-leak cases, component tests).
- Attack suite: 18 cases through the real harness, results in
  [docs/attack_table.md](../docs/attack_table.md); entry point `src/eval/attacks.py`. A19 (a clicked
  button used as proof of what the user said) is covered by tests, not by the suite.
- Scoring evals on gpt-6-luna: `src/eval/ranking.py` on the main set (24 pairs) and on
  `data/scoring_cases/` (12 pairs, with `--repeat`); numbers in [docs/progress.md](../docs/progress.md).
- Metrics (`/metrics`), OpenTelemetry traces to Tempo, a Grafana dashboard, and the Logs page.

## 10. Findings and open points

- The harness path was read in the code and is covered by tests; it was not re-run live in this
  review.
- **Not verified here:** `scripts/deploy.py --smoke` against a real model; Grafana and Tempo with real model
  traces. Next.js app: the Reject path and the approval countdown against the live backend, that the SSE stream
  is unbuffered end to end, keyboard order, and browser end-to-end tests (Playwright was cut for time).
- Streamlit listens on all interfaces (its log shows `:::8501`) and holds the user's API key. The
  backend listens on 127.0.0.1 only. Starting Streamlit with `--server.address 127.0.0.1` would
  close this; not done yet.
- Schema `max_length` bounds are read once at import, so changing them needs a restart.
- Open from the plan: ask the instructor whether the seven named roles must be separate agents;
  strengthen the A1 measurement; a live hostile-page test (A9).

## 11. Diagram

Interactive diagrams generated with Archify are committed in [docs/diagrams/](../docs/diagrams/README.md),
with the date each one reflects. A diagram is a picture of the code at that date: regenerate it
rather than edit it. The runtime architecture and approval-sequence diagrams exist in two versions, one per web
UI (`-streamlit` and `-nextjs`; only the one being presented matters); the Next.js ones were generated on
2026-12-05 and the Streamlit ones are the earlier versions. The data-model and scoring diagrams date from 2026-11-24; the harness and sessions diagrams
from 2026-11-22.
