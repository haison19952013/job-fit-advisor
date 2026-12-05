# Scenario 3: monitor services

No upload files: this scenario shows the evidence left by scenarios 1 and 2, so **run them first** in the same session.

## Open, in this order
| Service | Local URL | Show |
|---|---|---|
| Grafana | http://localhost:3000 | calls, denials by step (the denials from scenario 2), latency, cost |
| Mailpit | http://localhost:8025 | the one email from scenario 1 |
| Tempo (in Grafana, Explore > Tempo) | http://localhost:3000/explore | one traced turn; search by `chat.session_id` |
| Logs page | in the app | the same chat as a timeline of six steps per tool call |

Over the tunnel, use the public addresses `deploy.py --tunnel` prints (Grafana and Mailpit ask for the password set in `.env`).

## Expected
- Denials from scenario 2 appear on the dashboard (bob's `user_missing_scope`, the refused send).
- Exactly one email, to the posting's own address.

## Before the demo
- Docker stack running; Grafana dashboard loaded; `OTLP_ENDPOINT` set so traces exist.
- Note: the attack table says the Grafana view of denials was never run against real data. Check it on 2026-12-06.
