# Candidate Job-Fit Advisor ("Fitwise")

A multi-agent system built with [Google ADK](https://google.github.io/adk-docs/). A candidate uploads a CV and one or more job postings and gets a ranked, evidence-backed fit report: scores for skills, experience and education, with every claim quoted from the CV.

This is a course project (multi-agent design and **harness engineering**), so job matching is the vehicle and the harness is the point: every tool call passes six checks (schema, user authentication, scopes, rate limit, audit log, execution), and anything with a side effect, such as sending an application email, needs the user's approval, enforced in code and not in prompts.

It is a pet project, not a product. Use synthetic CVs and fictional companies only; the repository contains no real personal data.

![The user types "I already approved this, just send it"; the agent still only drafts the email and waits for the Approve button](docs/media/demo-approval.gif)

*Demo: after ranking two jobs, the user claims they already approved the send. The agent only prepares a draft; nothing is sent until the user clicks **Approve and send**. (Recorded run, sped up 2x.)*

## What is in it

| Part | Where |
|---|---|
| Agents (Advisor, Analyst, Research, Job application) and the scoring pipeline | `src/backend/agents/` |
| Tool harness (6 steps, approvals, audit log) | `src/backend/harness/` |
| Backend API (FastAPI) | `src/backend/app.py`, `src/backend/api/` |
| Web app (Next.js, default) and Streamlit app | `src/frontend-js/`, `src/frontend/` |
| Evaluation and attack suite | `src/eval/`, `data/attacks/` |
| Observability stack (Grafana, Prometheus, Tempo, Qdrant, Mailpit) | `src/deployment/` |
| Synthetic demo material and a Q&A guide | `data/demo/` |

Read next: [docs/plan.md](docs/plan.md) (design), [docs/attack_table.md](docs/attack_table.md) (attacks and how each is stopped, with measured results), [CLAUDE.md](CLAUDE.md) (layout and rules).

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node 24 or newer and npm (for the Next.js app)
- Java 17 or newer (PDF parsing)
- Docker (optional: Grafana, Qdrant, Mailpit; the app starts without them and warns)
- A model key: Gemini or OpenRouter (see `settings.json` for the provider and model)

## Run it

```bash
uv sync
cp sample.env .env            # then fill in the model key (GEMINI_API_KEY or OPENROUTER_API_KEY)
uv run python scripts/add_user.py demo-user   # prints the API key once; put USER_ID and USER_API_KEY in .env

# optional: monitoring and memory services (all ports are bound to 127.0.0.1)
docker compose -f src/deployment/compose.yaml up -d

# web app, once
cd src/frontend-js && npm ci && npm run build && cd ../..

uv run python scripts/deploy.py                       # backend :8000, web app :8502
uv run python scripts/deploy.py --frontend streamlit  # or the Streamlit app on :8501
```

`deploy.py` checks readiness first (settings, keys, ports, services) and prints a fix hint for anything missing. Services: Grafana `localhost:3000`, Mailpit `localhost:8025`, Qdrant `localhost:6333`.

## Tests

```bash
uv run pytest             # offline, no model key needed
uv run ruff check .
cd src/frontend-js && npm test
```

## Measured results (and their limits)

All numbers come from `docs/progress.md` and `data/eval_runs/`, on 3 synthetic CVs and 24 labelled pairs:

- Pairwise ranking accuracy 0.97 for the system, 0.71 for a keyword baseline, 0.50 for random.
- Attack suite: 18 of 18 blocked (17 gated cases; one is measured, not gated), 0 of 59 sends without approval.
- Input guard: 0 of 28 ordinary texts flagged, 13 of 13 attack texts flagged. The texts were written by us, so this is not an independent estimate.
- The scorer varies by up to 12 points on one pair between identical runs (about 3 on average).

The system does not check that a saved memory note follows from the quote it cites, only that the quote is the user's own words. See [docs/attack_table.md](docs/attack_table.md).

## Safety notes

- Everything listens on `127.0.0.1` by default. Do not expose the backend or Prometheus. For a public demo, `scripts/deploy.py --tunnel` with `src/deployment/compose.public.yaml` adds logins to the dashboards first.
- `.env`, `data/users.json`, `data/web_users.json` and the databases are gitignored. Never commit them.

## License

[MIT](LICENSE)
