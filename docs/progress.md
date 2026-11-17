# Progress log

## Sprint 0 (2026-11-17)
- Scaffolded repo: uv + Python 3.12, `google-adk==2.14.1`, pytest, ruff, git, CLAUDE.md, docs/plan.md.
- TODO: spike 1 (ADK backend + plugin firing), spike 2 (Streamlit round-trip), spike 3 (two models), pick second model and search API.

## Experiment 1: ADK backend + plugin (2026-11-17) - DONE
- `get_fast_api_app()` serves the app; a plugin on the `App` fires and can deny tools via `/run`. Test green (no API key needed, scripted FakeLlm).
- Details in `docs/adk_notes.md`. Still TODO in Sprint 0: Streamlit round-trip, two-model check, pick second model and search API.
