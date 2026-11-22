# Runtime architecture: findings from reading the code

Candidate Job-Fit Advisor, read at commit `dc2d371` (2026-11-22, after the Advisor became the orchestrator). This file records what the code
does today, with the file that proves each point. The design intent is in
[docs/plan.md](../docs/plan.md); where the two differ, the plan's "Changes since" list wins and this
file describes the implementation. The diagram that goes with it is generated, not committed (see
"Diagram" at the end).

## 1. The system in one paragraph

A candidate chats with an **Advisor** agent through a Streamlit page. The Advisor can score a CV
against job postings (a deterministic ADK `Workflow` that calls two Analyst agents), research a
company, remember facts about the user, and prepare a job application. A second agent drafts and, only
after the user's approval, sends the application email. Every tool call of every agent passes one
**Tool Harness**. The course goal is that harness and the evidence around it (tests, attack suite,
audit log, traces, approvals, memory); job matching is the vehicle.

## 2. Components (12, as in the diagram)

| Component | What it is | Where |
|---|---|---|
| Streamlit UI | The candidate's browser page: Chat, Logs and Memory; holds the API key; talks to the backend only through one HTTP client | [frontend/client.py](frontend/client.py), [frontend/Chat.py](frontend/Chat.py) |
| Backend API | Our own FastAPI app (`/ai`, `/files`, `/reports`, `/approvals`, `/logs`, `/memory`, `/healthz`, `/readyz`, `/metrics`); API-key middleware; a chat turn runs as a background task with a timeout | [backend/app.py](backend/app.py), [backend/api/middleware.py](backend/api/middleware.py), [backend/api/ai.py](backend/api/ai.py) |
| Advisor agent | The orchestrator: the only agent that talks to the user. Tools: list files, `score_jobs`, `get_report`, `memory_read`, `prepare_application`, `remember`, `recall`; sub-agents: the Research agent (`researcher`) and the Application agent (`job_application`) | [backend/agents/advisor/](backend/agents/advisor/) |
| Application agent | LLM sub-agent of the Advisor for one prepared job; drafts and sends the email (the send waits for the user's approval, answered in the same chat) | [backend/agents/job_application/](backend/agents/job_application/), [backend/tools/application_tools.py](backend/tools/application_tools.py) |
| Tool Harness | One ADK plugin on each `App`; the logic is plain Python and runs without an LLM | [backend/adk_plugins/harness_plugin.py](backend/adk_plugins/harness_plugin.py), [backend/harness/core.py](backend/harness/core.py) |
| Scoring pipeline | ADK `Workflow`: check input, score each posting with Analyst agents (`analyst_intake`, `analyst_scoring`), write the report | [backend/agents/workflow/pipeline.py](backend/agents/workflow/pipeline.py) |
| app.db | SQLite: append-only audit log, approvals, reports, drafts, uploads | [backend/harness/audit.py](backend/harness/audit.py), [backend/services/store.py](backend/services/store.py), [backend/services/approvals.py](backend/services/approvals.py) |
| sessions.db | SQLite: chat history (ADK `SqliteSessionService`), kept in its own file so ADK's schema never touches app.db | [backend/app.py](backend/app.py), [config.py](config.py) `session_db` |
| LLM provider | Gemini (native) or OpenRouter (LiteLLM), chosen in `settings.json`. Called by the Advisor, the Application agent, the Analyst steps of the scoring pipeline and the Research agent | [config.py](config.py) `build_llm` |
| Qdrant | Long-term notes about the user | [backend/services/vector_memory.py](backend/services/vector_memory.py) |
| Web and search | `fetch_url` (https only) and a Gemini search sub-agent, used by the Research agent | [backend/tools/research_tools.py](backend/tools/research_tools.py), [backend/tools/research_company_tool.py](backend/tools/research_company_tool.py) |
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
   a valid `X-API-Key`. The frontend never imports backend code or reads the database.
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

## 7. Configuration

[config.py](config.py): `settings.json` is the source of truth with no defaults in code; `.env`
holds only secrets plus `USER_ID`; precedence is real env var, `.env`, `settings.json`. Limits and
per-tool rate limits are in `settings.json` too. `uv run python -m src.config` lists each value and
where it came from.

## 8. Running and checking it

[deployment/](deployment/) holds the launcher, user setup and the Docker stack. `scripts/deploy.py`
runs a preflight (settings, user and scopes, model key, free ports, Docker services), waits for
`GET /readyz` (databases writable, agents served, memory loaded), and with `--smoke` uses the stack
once. Required checks stop start-up; observability services only warn.

## 9. Evidence that exists

- Tests: `uv run pytest` (416 at this commit), including harness steps without an LLM.
- Attack suite: 18 cases through the real harness, results in
  [docs/attack_table.md](../docs/attack_table.md); entry point `src/eval/attacks.py`.
- Metrics (`/metrics`), OpenTelemetry traces to Tempo, a Grafana dashboard, and the Logs page.

## 10. Findings and open points

- The harness path was read in the code and is covered by tests; it was not re-run live in this
  review.
- **Not verified here:** `scripts/deploy.py --smoke` against a real model; the Memory and Logs pages
  in a browser; Grafana and Tempo with real model traces.
- Streamlit listens on all interfaces (its log shows `:::8501`) and holds the user's API key. The
  backend listens on 127.0.0.1 only. Starting Streamlit with `--server.address 127.0.0.1` would
  close this; not done yet.
- Schema `max_length` bounds are read once at import, so changing them needs a restart.
- Open from the plan: ask the instructor whether the seven named roles must be separate agents;
  strengthen the A1 measurement; a live hostile-page test (A9).

## 11. Diagram

An interactive diagram of section 2 to 4 was generated with Archify into `.archify/` (ignored by git,
so regenerate it rather than expect it in the repo). Each component carries file and line ranges at
the commit above.
