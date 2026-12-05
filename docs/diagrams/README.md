# Diagrams

Standalone interactive HTML files (open them in a browser), generated with Archify and checked with
its automated gates (validate, deliver, check, browser check). They were not all visually reviewed.
Each one is a picture of the code at the date below; the code and `src/SPEC.md` are the source of
truth, so regenerate a diagram rather than edit it.

| File | Shows | As of |
|---|---|---|
| [architecture-runtime-streamlit.html](architecture-runtime-streamlit.html) | The runtime with the **Streamlit** frontend: UI, API, Advisor (orchestrator), harness, scoring pipeline, databases, trust boundaries | 2026-11-24. Includes the two searches (Google and Tavily), the next-step buttons and the rebuilt `app.db` |
| [architecture-runtime-nextjs.html](architecture-runtime-nextjs.html) | The same runtime with the **Next.js (Fitwise)** frontend, plus its trust boundary: the browser never sees the API key (backend-for-frontend), CSRF check, loopback Host check, nonce CSP, SSE pass-through | 2026-12-05 |
| [workflow-harness-tool-call.html](workflow-harness-tool-call.html) | The six harness steps on one tool call, and where a call is refused | 2026-11-22 |
| [sequence-apply-approval-streamlit.html](sequence-apply-approval-streamlit.html) | Applying to a job with the **Streamlit** frontend: draft, approval card, one-time approval, send | 2026-11-22 |
| [sequence-apply-approval-nextjs.html](sequence-apply-approval-nextjs.html) | The same flow with the **Next.js (Fitwise)** frontend: browser, Next route handlers (SSE pass-through, `GET /api/approvals/[id]`, `POST /api/chat/[id]/confirm`), then the backend as before; the user is folded into the browser participant | 2026-12-05 |
| [workflow-fit-scoring.html](workflow-fit-scoring.html) | How a CV is scored against a job (scoring v2: periods, experience by code, core requirement) | 2026-11-24 |
| [erd-data-model.html](erd-data-model.html) | The application database (`app.db`, layout 3): the document chain with its foreign keys, and what is kept apart on purpose. Generated from `src/backend/services/tables.py` | 2026-11-24 |
| [erd-sessions-db.html](erd-sessions-db.html) | The chat history database (`sessions.db`) | 2026-11-22 |
