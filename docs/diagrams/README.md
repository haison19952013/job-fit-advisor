# Diagrams

Standalone interactive HTML files (open them in a browser), generated with Archify and checked with
its automated gates (validate, deliver, check, browser check). They were not all visually reviewed.
Each one is a picture of the code at the date below; the code and `src/SPEC.md` are the source of
truth, so regenerate a diagram rather than edit it.

| File | Shows | As of |
|---|---|---|
| [architecture-runtime.html](architecture-runtime.html) | The runtime: UI, API, Advisor (orchestrator), harness, scoring pipeline, databases, trust boundaries | 2026-11-24. Includes the two searches (Google and Tavily), the next-step buttons and the rebuilt `app.db` |
| [workflow-harness-tool-call.html](workflow-harness-tool-call.html) | The six harness steps on one tool call, and where a call is refused | 2026-11-22 |
| [sequence-apply-approval.html](sequence-apply-approval.html) | Applying to a job: draft, approval card, one-time approval, send | 2026-11-22 |
| [workflow-fit-scoring.html](workflow-fit-scoring.html) | How a CV is scored against a job (scoring v2: periods, experience by code, core requirement) | 2026-11-24 |
| [erd-data-model.html](erd-data-model.html) | The application database (`app.db`, layout 3): the document chain with its foreign keys, and what is kept apart on purpose. Generated from `src/backend/services/tables.py` | 2026-11-24 |
| [erd-sessions-db.html](erd-sessions-db.html) | The chat history database (`sessions.db`) | 2026-11-22 |
