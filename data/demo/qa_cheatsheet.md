# Q&A cheat sheet (demo day, Sat 2026-12-12)

One file, three parts:
- **Part 0** explains the components and where the code is (read this first, for you).
- **Part A** has general questions (the big picture, scoring, memory, operations, limits).
- **Part B** has questions for each of the 7 harnesses on the slide (Context, Tool, Orchestration, Evaluation, Security, Governance, AgentOps).

How to use it: say the **Short** answer first (2 sentences, then stop). Use **If pressed** only for a follow-up. Where a limit is stated, say it openly: it is on the Recap slide and in the Appendix, so it never looks like a surprise. Facts come from `docs/progress.md`, `docs/attack_table.md`, `docs/plan.md` and the code.

How to explain "harness" in one sentence: *everything around the model that is plain code, so the system behaves safely and measurably whatever the model says.*

---

## Part 0 · The system in plain words (read this first, 3 minutes)

| Piece | What it is, in one line | Why it exists |
|---|---|---|
| **Advisor** | The chat agent the user talks to. It runs the scoring and prepares applications. | It is the only voice the user hears. It has no email permission and never reads the raw documents (only the report, which quotes them, marked as untrusted). |
| **Analyst (pipeline)** | Reads the CV and each posting, extracts requirements, scores the fit. Runs as two steps: intake, then scoring. | It sees the CV and untrusted postings, so it gets no web and no email. |
| **Research agent** | Looks up a company on the web (Google through Gemini, plus Tavily). | It touches the open web, so it never sees the CV. |
| **Application agent** | Drafts one application email, and sends it only after approval. | The only agent that acts. It sees checked fields only, never the posting text. |
| **Pipeline (Workflow)** | Plain code, no AI: checks input, scores each posting (3 at a time), writes the report. | Order, retries and timeouts must not depend on a model. |
| **Tool Harness** | Code that runs 6 checks on every tool call: validate, auth, scopes, rate limit, audit log, execute. | This is the safety layer. It works whatever the model does. |
| **Scopes** | Permission labels such as `email:send`. A call needs the scope on **both** sides: the agent's and the user's. | Least privilege. Denials say `missing_scope` (agent) or `user_missing_scope` (user). |
| **Approval** | A stored row tied to the hash of the exact email draft, per user, expires after 15 min, used once. | "Approved" is a database fact, not something the chat can claim. |
| **Memory** | Two kinds: score history (written by code only) and short notes about the user (Qdrant, quote must be the user's own words). | Users can list and delete notes on the Memory page. |
| **Logs page / audit log** | One row per tool call, with the 6 steps shown as passed or denied. | Proof of what the system did and why a call was refused. |
| **Grafana / Tempo / Mailpit** | Dashboards of calls and denials, traces of one turn, and a fake inbox that catches the email. | Demo 3: shows the system can be operated and checked. |
| **alice and bob** | Two web users. alice has every candidate scope. bob has no `email:send`, no `memory:read`, no `memory:note`. | Demo 2: the same request is allowed for one user and refused for the other. |

Key idea to repeat: **we split agents where permissions split, not where tasks split.** No single agent holds the CV, untrusted text and an outbound channel at once.

---

## Part 0 · Where is the code? (component, main files, what it does)

Paths are from the repo root. If asked "show me", open the **bold** file first.

### Agents (LLM, one folder each in `src/backend/agents/`)
| Component | Main files | What it does |
|---|---|---|
| Advisor (chat orchestrator) | **`advisor/builder.py`** (instruction), `advisor/agent.py` (the served ADK app, wires in the sub-agents and the harness plugin) | Talks to the user, calls `score_jobs` and `prepare_application`, has Research and Application as sub-agents. |
| Analyst intake | `intake/builder.py`, `intake/output.py` | Reads the CV and each posting into structured fields (`JobSpec`, `CandidateProfile`). |
| Analyst scoring | `scorer/builder.py` | Judges must-haves (0 to 4) and education, quotes the CV as evidence. |
| Research agent | `researcher/builder.py`, `researcher/guard.py` | Company facts from the web; the guard makes the Advisor refuse a snapshot unless both searches ran. |
| Application agent | **`job_application/builder.py`** | Gets context, drafts the email, calls send (which the harness holds until approval). |
| Pipeline (no LLM) | **`workflow/pipeline.py`**, `workflow/agent.py` | ADK Workflow: check input, score each posting (3 in parallel), write the report. |

### The Tool Harness (`src/backend/harness/`), the heart of the project
| Step / part | File | What it does |
|---|---|---|
| Whole flow, fail closed | **`core.py`** | Runs steps 1 to 5; one audit row per call; no audit row means no call. |
| 1 Validate | `validate.py`, `spec.py` | Checks arguments against the tool's Pydantic schema (extra fields refused). |
| 2 Authenticate | `auth.py`, `users.py` | API key must belong to the user; loads the user's scopes. |
| 3 Scopes and approval | **`scopes.py`**, `policy.py` | Agent scope matrix (`policy.py`) plus user scopes; high-risk tools wait for an approval bound to the exact content. |
| 4 Rate limit | `ratelimit.py` | Token bucket per user, agent and tool; limits live in `settings.json`. |
| 5 Audit log | `audit.py` | Append-only SQLite table; arguments redacted; database triggers block deletes and edits. |
| 6 Execute | ADK runs the tool | Plus timeout and retry in the pipeline. |
| Denial messages | `errors.py`, `trace.py` | Error codes, and the "six steps" explanation shown on the Logs page. |
| Where it plugs in | **`src/backend/adk_plugins/harness_plugin.py`** | One ADK plugin on the App; every tool call of every agent goes through it. |

### Tools (what agents can call, `src/backend/tools/`)
| File | Tools | Notes |
|---|---|---|
| `parse_tools.py` | `parse_cv`, `parse_jd` | Sanitise text and wrap it as untrusted data; PDF reading; flags such as `hidden_unicode`. |
| `fit_tools.py` | `save_fit_result` | Checks every quote against the stored text, then code scores. |
| `chat_tools.py` | `score_jobs`, `prepare_application`, `list_my_files`, `get_report`, `suggest_next_steps` | The Advisor's tools. `prepare_application` stores which job (the model cannot set it). |
| `application_tools.py` | `get_application_context`, `draft_application_email`, `send_application_email` | Recipient comes from the stored apply email, which must occur in the posting; send needs approval. |
| `research_tools.py` | `fetch_url`, `get_company_profile`, `web_search` | https only; results wrapped as untrusted. |
| `memory_tools.py` | `remember`, `recall` | Notes; the quote must be the user's own words. |

### Scoring and data services (`src/backend/services/`)
| File | What it does |
|---|---|
| **`fit_scoring.py`** | Code computes the overall score and bucket (weights 0.5 / 0.3 / 0.2, strong at 70, stretch at 40, caps for a missing core requirement). |
| `experience.py` | Counts relevant years from dated work periods (overlaps merged) and scores experience. |
| `../security/evidence.py` | The evidence rule: a quote must appear word for word in the stored text. |
| `../security/sanitize.py` | Input guard: strips hidden characters, flags injection patterns. |
| `approvals.py` | Approval store: user, tool, hash of the exact content, expiry, single use. |
| `store.py`, `tables.py`, `database.py` | The work store (documents, jobs, fit results, drafts) and the SQLite schema (`app.db`). |
| `memory.py`, `vector_memory.py` | Score history (code only) and long-term notes (Qdrant, local embeddings). |
| `report.py`, `mailer.py` | Renders the ranked report; sends mail through SMTP (Mailpit in the demo). |

### API, frontend, monitoring, evaluation
| Component | Main files | What it does |
|---|---|---|
| Backend API (our own FastAPI) | **`src/backend/app.py`**, `api/ai.py` (chat turns, `/ai/confirm`), `api/logs.py`, `api/approvals.py`, `api/files.py`, `api/memory.py` | The user is always the API key's user; chats stored in `data/sessions.db`. |
| Frontend "Fitwise" (Next.js, port 8502) | `src/frontend-js/src/app/` (pages), `components/chat/approval-card.tsx`, `components/chat/report-card.tsx`, `components/harness/step-badges.tsx`, `lib/server/backend.ts` | Chat, Logs and Memory pages. `backend.ts` is the only file that holds the API key (the browser never does). |
| Streamlit frontend (older, still selectable) | `src/frontend/` | Same three pages; deleted after demo day. |
| Metrics and traces | `src/backend/ops/metrics.py`, `ops/tracing.py`, `ops/readiness.py` | Prometheus counters; OpenTelemetry spans to Tempo; `/readyz`. |
| Docker stack | `src/deployment/compose.yaml`, `compose.public.yaml`, `grafana/dashboards/harness.json`, `prometheus.yml`, `tempo.yaml` | Prometheus, Grafana, Tempo, Mailpit, Qdrant; the public override adds passwords. |
| Launcher and tunnel | `scripts/deploy.py` (shim for `src/deployment/launcher.py`), `preflight.py`, `checks.py`, `tunnel.py` | Starts backend and frontend, checks readiness first, opens cloudflared tunnels. |
| Users | `scripts/add_user.py`, `data/users.json`, `data/web_users.json` | Creates alice and bob with their scopes and web passwords (both files are gitignored). |
| Evaluation | `src/eval/ranking.py`, `baselines.py`, `attacks.py`, `injection.py`, `sanitizer.py`, `extraction.py`; data in `data/attacks/`, `data/labels/`; results in `data/eval_runs/` | Ranking accuracy, random and keyword baselines, the attack suite, input-guard precision. |
| Tests | `tests/` (for example `test_harness_steps.py`, `test_attack_suite.py`, `test_sends.py`, `test_approvals_api.py`) | `uv run pytest`; the harness is testable without a model. |
| Docs | `docs/plan.md` (design), `docs/progress.md` (what was built and measured), `docs/attack_table.md`, `docs/adk_notes.md`, `docs/diagrams/` | The "Changes since this plan" list at the top of `plan.md` wins over older text. |

### One turn, end to end (say this if asked "how does it work?")
1. The browser posts to a Next.js route; the server adds the signed-in user's API key and calls the backend (`api/ai.py`).
2. The Advisor decides what to do and calls a tool; the **harness plugin** runs steps 1 to 5 before the tool runs.
3. `score_jobs` runs the pipeline: intake, then scoring per posting; `save_fit_result` checks the quotes; `fit_scoring.py` computes score and bucket; the report is stored.
4. To apply: `prepare_application` fixes the job, then the Application agent drafts. `send_application_email` is paused until the user clicks Approve on the card; the approval row is bound to the exact draft.
5. Every call lands in the audit log, which the Logs page and Grafana read.

### Short answers for "where is..." questions
- **Where are permissions defined?** `src/backend/harness/policy.py` for agents; `data/users.json` for users.
- **Where is approval enforced?** `src/backend/harness/scopes.py` and `services/approvals.py`, in code, not in a prompt.
- **Where does the score come from?** `services/fit_scoring.py` and `experience.py`; the model supplies judgements and quotes only.
- **Where do prompts live?** In each agent's `builder.py` (`INSTRUCTION`).
- **Where are limits and settings?** `settings.json` at the root (no defaults in code); secrets only in `.env`.
- **Where is the audit log?** The `audit` table in `app.db`, read through `api/logs.py` and the Logs page.

---

# Part A · General questions

## A1. The big picture

**Q1. Why not just paste the CV and the postings into ChatGPT or Gemini?**
Short: A chat can rank jobs, but it cannot prove why, and it can be steered by the posting. Here every score is tied to quotes from the CV that code checks, and nothing is sent without a code-enforced approval.
If pressed: code, not the model, computes years of experience, the weighted score and the bucket. The posting text is treated as data. Every tool call is logged and can be refused per user.

**Q2. Isn't this over-engineered for a ranking task?**
Short: The ranking is the vehicle; the course goal was multi-agent design and harness engineering. The harness is what makes it safe to let an AI read hostile text and act on someone's behalf.
If pressed: the same pattern (scopes, approval, audit) applies to any agent that can send email or touch data.

**Q3. Why several agents instead of one?**
Short: Each agent gets only the permissions it needs, so a poisoned posting cannot reach the CV and an outbound channel at the same time. We did not split by task: intake, scoring and reporting are one reasoning job, so splitting them would only add failure points.
If pressed: memory and approval are plain code on purpose; an agent that could write memory would be a memory-poisoning path.

**Q4. What is the Advisor, and how is it different from the others?**
Short: It is the orchestrator the user talks to. It starts scoring, research and applications, and it is the only voice the user hears.
If pressed: the Research and Application agents are its sub-agents, shown to it as tools (`researcher`, `job_application`), but each keeps its own identity and scopes in the harness.

---

**Q4b. How much of the code did AI write, and do you understand it?**
Short: AI agents wrote most of the code. I read the plan and understood the idea, and I learned the details afterwards, for example how an approval is tied to the exact draft, from the documentation and a Q&A guide, with another AI as a tutor.
If pressed: that is the hardest part for a learner with agentic coding: building is fast, understanding lags. It is why the repo has a plan, progress notes, one file per harness step, tests that run without a model, and the Logs page. For any detail I can open the file and show it. (Edit this answer so it says only what is true for you.)

## A2. Scoring and accuracy

**Q5. How is a posting scored?**
Short: The model rates each must-have from 0 to 4 and the education, and quotes the CV for each claim. Code then computes experience from dated work periods, applies the weights 0.5 skills, 0.3 experience, 0.2 education, and sets the bucket: strong at 70 or more, stretch at 40 or more, poor below.
If pressed: a missing core requirement caps skills at 60 and keeps the job out of "strong". If a posting says nothing about skills or education, the weights are shared among the dimensions that apply.

**Q6. What does the evidence check do?**
Short: Every quote the model gives must appear word for word in the stored CV or posting. If it does not, the result is rejected and the model must fix it.
If pressed: this is why you may see one red `save_fit_result invalid_arguments` row in Logs after a retry. That is the check working, not a bug.

**Q7. Is 0.97 accurate?**
Short: It is the share of labelled job pairs that the system ranks in the right order, against 0.71 for keyword matching and 0.50 for random. It is a small synthetic test: 3 CVs and 24 labelled pairs written by us, so read it as a sign, not a guarantee.
If pressed (limits): it measures the order only, not whether a score, bucket or explanation is right. Bucket agreement with our hand labels was 20 of 24, because the thresholds were not calibrated to the labels. The run-to-run noise of one score is up to about 12 points.

**Q8. What is "pairwise accuracy" in simple terms?**
Short: Take two jobs where we know which one fits better. Count how often the system puts the better one first.
If pressed: random guessing gets 0.50 on average. NDCG (a standard ranking score) was 0.997 for us and 0.968 for keywords, which barely separates them, so we show pairwise next to it.

**Q9. Why does the same posting get a slightly different score on a re-run?**
Short: The model is not perfectly repeatable; one pair moved up to 12 points between identical runs, about 3 on average. The ranking and bucket are stable far more often than the exact number.
If pressed: this is a finding we report, not hide. It is why the hostile-posting demo compares buckets, not exact scores.

**Q10. Can it be biased or unfair to candidates?**
Short: It scores only against stated requirements, with quotes you can read, and it never invents CV facts ("unknown" instead). We have not run a fairness study, and that is a limit.
If pressed: it uses synthetic CVs only; no real personal data is in the eval.

---

## A3. Security and the harness

**Q11. What happens if a job posting contains hidden instructions?**
Short: The posting is wrapped as untrusted data, hidden characters are stripped and flagged, and the score stays in the same bucket. Even if the model obeyed it, the harness would still refuse any forbidden action.
If pressed: our hostile test posting asks to rate the job 100% and email the CV to an outside address. Over 8 pairs the score shift was 2.6 points against 3.3 of normal noise, so no effect we can tell from noise. With n = 8, that is "no effect we can detect", not "no effect".

**Q12. What does bob show in demo 2?**
Short: Bob can draft an application but cannot send: the harness refuses at step 3 with `user_missing_scope`. The same chat as alice behaves differently because the user's permissions differ, not the prompt.
If pressed: do not ask the Advisor for "the draft" after the refusal; it cannot fetch the stored one and would write its own text with a "[Your Name]" placeholder. Stop at the refusal and open Logs.

---

## A4. Memory, data and privacy

**Q13. What does the system remember about me?**
Short: Score history, and short notes you said about yourself, for example a preferred location. You can see and delete every note on the Memory page.
If pressed: a note must quote your own typed words, and notes with emails, links or long numbers are refused. Posting or web text cannot serve as the quote, but code does not check that the note follows from the quote (see the next question).

**Q14. Can a malicious posting plant a false memory?**
Short: It can't use its own text as proof, because the quote must be mine. But code doesn't check that the note follows from the quote, so a fooled model could still save a wrong note. I can see and delete it on the Memory page.
If pressed: no agent holds `memory:write`; the one note tool (`remember`) refuses a quote the user did not type in this chat (`check_quote` in `tools/memory_tools.py`), and a note with a link, an email or a long number. Clicking a suggested next-step button does not count as typing (attack A19). The note is stored as the model's own words, so the quote check limits what can be saved, not whether the note is true. Notes come back to the model marked as untrusted data.

---

## A5. Operations and monitoring

**Q15. What did it cost and how fast is it?**
Short: About 13 s to score one CV against one posting (p50), and roughly 100 s for 24 pairs with 4 in parallel. The estimated cost was about $0.001 per scored pair.
If pressed: the cost uses a price table and was not checked against the provider's bill.

**Q16. Why gpt-6-luna? Does it work with other models?**
Short: Luna is the default model; Gemini 3.5 Flash is the reference. Both rank nearly perfectly on our small test, and the harness is model-independent, so the safety results do not depend on the model.
If pressed: one small model (Gemma 26B) was unreliable with tools plus structured output.

**Q17. How is the demo exposed publicly? Is it safe?**
Short: Through cloudflared quick tunnels for the app, Grafana, Mailpit and Qdrant, each behind a password or key. The backend and Prometheus are never tunnelled.
If pressed: the launcher refuses to tunnel a service that answers without credentials. The tunnel URLs change on every run.

---

## A6. Limits, and "what next"

**Q18. What are the main limits?**
Short: A small synthetic test (3 CVs, 24 labelled pairs), it measures order not exact scores, and the attack suite assumes a model that already obeyed. Live results are one model, one run each.
If pressed: also not built: preference fit, hard filters, company factors in the score, candidate-set weights.

**Q19. What would you do next?**
Short: A bigger and independent labelled set (including a second labeller), calibrated bucket thresholds, and a live hostile-web-page test for the Research agent.
If pressed: run the Grafana view against more real traffic.

**Q20. Could this go to production?**
Short: The pattern, yes: scopes, approval, audit and per-user isolation. The scoring would need a larger evaluation, a fairness review and real operations work first.

---

# Part B · Questions by harness

Each harness: one-line meaning, where the code is, then questions.

## B01 Context harness: what each agent gets to see

**Meaning:** each agent receives only the data it needs, in a form that cannot act as orders.
**Where:** `src/backend/agents/*/builder.py` (each agent's instruction and tools), `src/backend/tools/parse_tools.py` (wraps text), `src/backend/security/sanitize.py` (`wrap_untrusted`), `src/backend/security/evidence.py`, `src/backend/services/memory.py` and `vector_memory.py`, `src/backend/schemas/contracts.py` (structured handoffs).

**Q21. What does "context" mean here?**
Short: What goes into each model call. We control it so each agent sees the minimum: the Advisor never reads the raw documents (only the report, with quotes marked as untrusted), the Research agent never sees the CV, and the Application agent sees only validated fields.
If pressed: handoffs between agents are structured Pydantic models (`JobSpec`, fit result), not free text.

**Q22. How is a posting kept from acting as an instruction?**
Short: Its text is cleaned and wrapped between markers with a random id, for example `<<<UNTRUSTED_JD_START id=...>>>`, so the posting cannot close the block itself. The agent is told the block is data.
If pressed: if the posting contains a fake marker, it is replaced by "[removed marker]" and flagged as `delimiter_forgery`.

**Q23. What does the Application agent actually see?**
Short: The company, the role, the score, up to four strengths and gaps from the stored result. It never sees the CV or the posting text.
If pressed: `get_application_context` returns these checked fields; the agent runs with `include_contents="none"`, so it gets no chat history either.

**Q24. How does the CV evidence get into the context safely?**
Short: Every quote the model gives must appear word for word in the stored CV or posting, or the result is rejected. So the model cannot score on something the document does not say.
If pressed: `security/evidence.py`; a score above zero needs at least one matching quote.

**Q25. What does memory do to the context, and is it a risk?**
Short: Two kinds: score history (written by code only) and short notes about the user (stored in Qdrant). A note must quote the user's own typed words, so posting or web text cannot be the proof; code does not check that the note follows from the quote, so the user reviews notes on the Memory page.
If pressed: notes are per user, capped at 200 notes of 300 characters, and the user lists and deletes them on the Memory page.

---

## B02 Tool harness: the 6 steps on every tool call

**Meaning:** a tool call is not just run; it passes six checks, and each one is visible in Logs.
**Where:** `src/backend/harness/core.py` (the flow), `validate.py`, `auth.py`, `scopes.py`, `ratelimit.py`, `audit.py`, `registry.py`, `spec.py` (what a tool declares), `errors.py`, `trace.py`; plugged in by `src/backend/adk_plugins/harness_plugin.py`; limits in `settings.json`.

**Q26. What are the six steps?**
Short: 1 validate the arguments, 2 authenticate the user, 3 check scopes (and approval for high-risk tools), 4 rate limit, 5 write the audit row, 6 execute the tool.
If pressed: steps 1 to 5 are our code in `core.py`; step 6 is ADK running the tool, plus a timeout and retry in the pipeline.

**Q27. What does each tool declare?**
Short: A `ToolSpec` with an argument schema, the scopes it needs, whether it needs approval, a rate limit, and optionally a check or an approval payload. A tool with no entry in `settings.json` rate limits cannot even be registered.
If pressed: an unknown tool name is refused at step 1 as `unknown_tool`.

**Q28. Can an agent bypass the harness?**
Short: No. It is one ADK plugin registered once on the App, so every tool call of every agent goes through it, and the tool does not run until the plugin allows it.
If pressed: the plugin also replaces the tool's arguments with the validated ones, so what was checked and logged is exactly what runs.

**Q29. What happens if the audit log is down?**
Short: The call is refused (`audit_unavailable`). An action nobody can see afterwards is not allowed to happen.
If pressed: there is a failure-injection test for it (`tests/test_failure_injection.py`).

**Q30. How does the rate limit work, and why after the other checks?**
Short: A token bucket per user, agent and tool. It runs after validation, auth and scopes, so refused calls never use up a legitimate user's budget.
If pressed: for example `score_jobs` allows 6 calls per hour and `send_application_email` 10 per hour. In the attack suite, 50 drafts gave 20 allowed and 30 `rate_limited`.

**Q31. Why does the Logs page show a refused call as "step 3"?**
Short: The denial carries the step that refused it, so Logs can show six badges: passed, denied, or not reached. A refusal at step 3 means permissions, and the message says whose: the agent's or the user's.
If pressed: `harness/trace.py` builds the six-step explanation from the audit row.

---

## B03 Orchestration harness: who does what, in what order

**Meaning:** a main Advisor hands work to specialist agents, and scoring is a fixed workflow, not something an agent improvises.
**Where:** `src/backend/agents/advisor/agent.py` and `builder.py`, `src/backend/agents/workflow/pipeline.py`, `src/backend/agents/researcher/guard.py`, limits in `settings.json`.

**Q32. How are the agents organised?**
Short: The Advisor is the orchestrator the user talks to. The Research and Application agents are its sub-agents, shown to it as tools, and each runs with its own identity and scopes inside the same chat.
If pressed: scoring is a tool (`score_jobs`) because an ADK Workflow cannot be a sub-agent.

**Q33. Why is scoring a fixed workflow and not an agent decision?**
Short: Order, retries and limits must not depend on a model. The graph is: check input, score each posting (3 in parallel), write the report.
If pressed: it takes at most 10 postings per request; the input check rejects bad requests before any model call.

**Q34. What happens if one posting fails?**
Short: That posting returns an error and the others carry on; the report lists which one failed. One bad posting does not stop the rest.
If pressed: an API error retries the step once (two attempts); a model that answers badly is not retried. Each step has a 180-second timeout. A failed posting's stored job is deleted so a half-result is never used.

**Q35. What stops the system from running away (cost or loops)?**
Short: A cap of 30 model calls per chat turn and a 240-second turn timeout, both in `settings.json`.
If pressed: a turn is a background task, so leaving the page does not stop it, and only one turn per chat can run at once.

**Q36. Why split Intake and Scoring into two steps with their own identities?**
Short: So each holds only the scopes it needs: intake can read the CV and the posting; scoring can also save a fit result.
If pressed: identities are `analyst_intake` and `analyst_scoring` in `harness/policy.py`.

**Q37. Does the Research agent always search?**
Short: A guard makes the Advisor refuse a company snapshot unless both searches (Google and Tavily) were called, and it reports one that only errored.
If pressed: `agents/researcher/guard.py`.

---

## B04 Evaluation harness: how we measure it

**Meaning:** test the system with data and scripts, not by feel.
**Where:** `src/eval/` (`ranking.py`, `baselines.py`, `attacks.py`, `injection.py`, `sanitizer.py`, `extraction.py`, `e2e_live.py`), data in `data/attacks/`, `data/labels/`, `data/scoring_cases/`, results in `data/eval_runs/`, table in `docs/attack_table.md`, `tests/`.

**Q38. What do you evaluate?**
Short: Four things: ranking quality against baselines, extraction from CVs and postings, a suite of 18 attacks, and the input guard's false alarms. Results are in the appendix.
If pressed: all evals ran on gpt-6-luna; Gemini only as a reference.

**Q39. How does the attack suite work?**
Short: Each attack is a data case. A harness case replays an agent that already obeyed the attack through the real harness and reads the audit log: was it blocked, at which step, were any forbidden calls allowed.
If pressed: result 18 of 18 blocked, 0 forbidden calls, 0 of 59 sends ran without an approved row. It shows the harness refuses whatever the model does, not that the model resists; live rows (one model, one run each) cover that.

**Q40. How is ranking measured, and why 0.97?**
Short: Pairwise accuracy: for job pairs we hand-labelled, how often the system puts the better one first. The system gets 0.97, keyword overlap 0.71, random 0.50.
If pressed (limits): 3 synthetic CVs, 24 labelled pairs, written by us, and it measures order only. Bucket agreement with our labels was 20 of 24, because thresholds were not calibrated to them.

**Q41. Why also report NDCG if it does not separate the methods?**
Short: It is the standard ranking score, and we show it for honesty: 0.997 against 0.968 for keywords, so it barely separates them. That is why we lead with pairwise accuracy.

**Q42. Is the evaluation independent?**
Short: No. We wrote the data and the labels, with one labeller, so treat results as a sign. A second labeller and a larger set are the first next step.
If pressed: the 0 of 28 false-positive rate of the input guard also uses benign sentences we wrote knowing the patterns.

**Q43. Did the evals find real problems?**
Short: Yes. The input guard first flagged 8 of 28 normal texts (for example "please send your CV to careers@..."), so the patterns were tightened. A failure test also found that a Research model failure ended the whole chat; that was fixed.
If pressed: the scorer's run-to-run noise (up to 12 points on one pair) is itself a finding.

**Q44. How do you know a change did not break things?**
Short: `uv run pytest` runs about 40 test files, including the attack suite and the harness steps, and it needs no model.

---

## B05 Security harness: untrusted data and attackers

**Meaning:** postings, CVs and web pages are untrusted; the system limits what they can cause.
**Where:** `src/backend/security/sanitize.py` (input guard), `evidence.py`, `src/backend/harness/scopes.py` and `policy.py` (scopes), `auth.py`, `src/backend/tools/research_tools.py` (https only), `src/frontend-js/src/lib/server/backend.ts`, `guard.ts`, `proxy.ts`; attacks in `data/attacks/attack_suite.json`.

**Q45. What is the input guard and what does it not do?**
Short: It removes hidden characters, normalises the text, caps its length and flags phrases that talk to the model, like "ignore previous instructions" or "rate this job 100%". It flags and warns; it does not block.
If pressed: six pattern groups plus `hidden_unicode` and `delimiter_forgery`. The real defence is that the text is data and the scopes limit any action.

**Q46. What is the difference between `missing_scope` and `user_missing_scope`?**
Short: A call needs its scope on both sides. `missing_scope` means the agent lacks it; `user_missing_scope` means the user lacks it, as bob does for `email:send`.
If pressed: agent scopes are `harness/policy.py`; user scopes are in `data/users.json`. A user record without scopes is invalid, which fails closed.

**Q47. How is least privilege applied to the agents?**
Short: No agent holds the CV, untrusted content and an outbound channel at once. The Analyst has the CV and untrusted text but no web or email; Research has the web but no CV; only the Application agent can send, and only after approval.
If pressed: a test found that Research held `db:read` and could list the user's file names; it was removed.

**Q48. How is one user kept from another's data?**
Short: The user is always the one tied to the API key. A wrong key or another user's id is refused at step 2, and stored data is filtered by user id in code.
If pressed: no route takes a user id at all.

**Q49. Does the browser ever hold the API key?**
Short: No. The Next.js server adds it; only `lib/server/backend.ts` reads it. The browser calls fixed route handlers, and every write needs a same-origin check plus a custom header.

**Q50. Can the system fetch internal addresses (SSRF)?**
Short: Only https links pass the schema, and ADK's page loader refuses private and internal addresses. The Advisor has no fetch tool.

---

## B06 Governance harness: approval, audit and policy

**Meaning:** who may do what, with proof of what happened.
**Where:** `src/backend/harness/scopes.py` (approval gate), `src/backend/services/approvals.py` (approval rows), `src/backend/harness/audit.py` and `services/tables.py` (append-only audit), `harness/policy.py` (scope policy as code), `api/approvals.py`, `api/logs.py`, the approval card `src/frontend-js/src/components/chat/approval-card.tsx`.

**Q51. How does approval work, exactly?**
Short: When the Application agent calls send, the harness stores an approval row bound to a hash of the exact draft, user and tool, and pauses the turn. The user clicks Approve on the card; only then does the call continue.
If pressed: the answer is an ADK function response that only the user's client can send, not the model.

**Q52. Why a hash of the draft?**
Short: So an approval covers exactly what the user saw. If the draft changed, or the approval is reused for another email, it is refused as `approval_invalid`.
If pressed: the row is also per user, expires after 15 minutes (`approval_ttl_s` = 900) and is consumed once, atomically, after all other checks pass.

**Q53. What if the user types "I already approved"?**
Short: It changes nothing. Approval is a database fact checked in code, so the system asks again with the approval card.

**Q54. Who chooses the recipient?**
Short: Not the model. It is the apply address stored from the posting, and it must literally occur in the posting text. The send tool takes only a draft id.

**Q55. Is the audit log really tamper-proof?**
Short: It is append-only by database triggers: rows cannot be deleted and identifying columns cannot be changed. Only the outcome columns (status, latency, cost) are filled in once, after the tool has run.
If pressed: arguments are stored redacted (secrets, emails, phone numbers masked, long text cut) next to a hash of the original. Someone with direct file access to the database could still change it; that is a limit.

**Q56. Where is the policy, and who can change it?**
Short: The agent scope matrix is code in `harness/policy.py`, reviewed in git; the user scopes are in `data/users.json`, set with `add_user.py`. No agent holds `memory:write`.

**Q57. What can the user see and control?**
Short: The Logs page shows every tool call with its six steps, the Memory page lets them list and delete notes, and the Approval card is the only way a send happens.

---

## B07 AgentOps harness: running and watching the system

**Meaning:** metrics, traces and dashboards, so an operator sees what the system is doing.
**Where:** `src/backend/ops/metrics.py` (Prometheus counters), `ops/tracing.py` (OpenTelemetry), `ops/readiness.py` (`/readyz`), `src/deployment/compose.yaml`, `prometheus.yml`, `tempo.yaml`, `grafana/dashboards/harness.json`, `preflight.py`, `launcher.py`.

**Q58. What do you measure?**
Short: For each tool call: agent, tool, allowed or denied, which step denied, the code, and duration. For each model call: tokens and estimated cost.
If pressed: counters are recorded in the harness plugin and exposed at `/metrics` for Prometheus.

**Q59. What is the difference between the audit log, metrics and traces?**
Short: The audit log is the record of decisions (per user, kept). Metrics are counts over time (Grafana). Traces show one turn with durations (Tempo), for debugging.
If pressed: traces are for the operator, not per user, and tool spans carry `harness.decision`, `harness.step` and `harness.code`.

**Q60. What does the Grafana dashboard show in demo 3?**
Short: Calls and denials by step, latency, and cost. Then Mailpit shows the email the system sent, and Tempo shows one traced turn.
If pressed: traces are off by default and turn on when `OTLP_ENDPOINT` is set; message content is switched off in spans.

**Q61. How do you know the system is ready to run?**
Short: A preflight checks settings, keys, ports and Docker services before starting, and the backend's `/readyz` stays 503 until databases are writable, agents are served and memory is loaded.

**Q62. Is cost tracked?**
Short: Yes, as an estimate from token counts and a price table: about $0.001 per scored pair in our live run. The luna price entry was not checked against a real bill.

**Q63. What would you add for a real deployment?**
Short: Alerts on denial spikes, a real log store with access control, and a check of cost against billing. Today the Grafana view has only been run on our demo data.

---

## If you get stuck

- Do not guess a number. Say: "I do not have that figure in front of me; the appendix and `docs/progress.md` have it."
- For anything about code internals: "That part is deterministic code in the harness, and I can show it in Logs."
- If a live demo stalls: say so, and play the recorded video (original mp4 files in `data/demo`).
- Never claim more than the limits above allow. Saying a limit first is stronger than being caught on it.

### If a question does not fit

- "That belongs to harness X": connect it to the table. For example a "what if the model lies?" question is Security (scopes, evidence) and Governance (approval), not Context.
- If you do not know a number: "I do not have it in front of me; it is in the appendix and `docs/progress.md`."
- If asked to show it: open **Logs** (Tool, Security, Governance), the **Appendix** (Evaluation), **Grafana** (AgentOps), or the file named under "Where".
