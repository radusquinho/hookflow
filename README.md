# Hookflow

Signed webhooks in, rule-based automations out. Hookflow is a small FastAPI service that receives events from other systems, checks their HMAC signature, stores each delivery once, matches it against rules written in YAML, and runs the resulting actions (create a task, notify a chat channel, add to a daily report) in a worker that retries failures with backoff.

It is built to sit behind [Request Desk](https://github.com/radusquinho/request-desk), which publishes every approval decision as a signed webhook, but any system that can POST JSON can use it. · [Portfolio](https://radusquinho.com/)

## What it does

```
Request Desk ──POST /hooks/request-desk──▶ verify X-Signature ──▶ store once (Idempotency-Key)
                                                │
                                                ▼
                                   match rules.yml ──▶ queue actions
                                                          │
                              worker (every few seconds) ◀┘
                              ├─ create_task   → GET /tasks
                              ├─ notify        → POST to Slack/Teams/any webhook URL
                              └─ report        → GET /reports/daily.csv (pandas)
```

Run with both services, this is what happened when `ana` asked for a 1,500 EUR expense and `luis` for an 8,000 EUR purchase:

| Event from Request Desk | Rules matched | Result |
| --- | --- | --- |
| `RULE_ESCALATED` (expense #1) | `big-expense-alert`, `daily-report` | notification "Expense request #1 from ana is above the manager limit" |
| `RULE_AUTO_REJECTED` (purchase #2) | `rejected-purchase-follow-up`, `daily-report` | task for `procurement`: "Tell luis how to go through procurement (request #2)" |
| `SUBMITTED` ×2 | `daily-report` | counted in the CSV |

## Rules

Rules live in [`rules.yml`](rules.yml). Every rule whose `when` matches queues its `do` actions:

```yaml
- name: big-expense-alert
  when:
    source: request-desk
    event: RULE_ESCALATED
    payload.type: EXPENSE          # dotted path into the JSON body
    payload.amount: { gt: 1000 }   # eq (default), ne, gt, gte, lt, lte, in
  do:
    - notify:
        url: ${HOOKFLOW_NOTIFY_URL}
        text: "Expense request #{requestId} from {requester} is above the manager limit."
```

`{field}` placeholders are filled from the payload. A rule with an unknown action or operator fails at startup, not at 3 a.m. when the event arrives. A missing field never matches instead of crashing.

## Run it

```sh
python -m venv .venv && .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:create_app --factory --reload
```

Interactive API docs on http://localhost:8000/docs. Send a signed test event:

```sh
python scripts/send_event.py RULE_ESCALATED requestId=13 type=EXPENSE requester=ana
curl http://localhost:8000/events
```

With Docker and PostgreSQL: `docker compose up --build`.

To connect Request Desk, start it with `DESK_WEBHOOK_URL=http://localhost:8000/hooks/request-desk` and the same secret on both sides (`DESK_WEBHOOK_SECRET` / `HOOKFLOW_SECRET`, `dev-secret` by default).

| Variable | Default | |
| --- | --- | --- |
| `HOOKFLOW_SECRET` | `dev-secret` | HMAC key for `X-Signature` |
| `HOOKFLOW_DATABASE_URL` | `sqlite:///./hookflow.db` | any SQLAlchemy URL, e.g. `postgresql+psycopg://...` |
| `HOOKFLOW_NOTIFY_URL` | empty | incoming-webhook URL for `notify`; empty = dry run |
| `HOOKFLOW_RULES` | `rules.yml` | rules file |
| `HOOKFLOW_WORKER_INTERVAL` | `5` | seconds between worker runs |
| `HOOKFLOW_MAX_ATTEMPTS` | `5` | attempts before an action is marked `failed` |

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/hooks/{source}` | `X-Signature: sha256=<hmac>`, `Idempotency-Key`, optional `X-Event-Type`. `202` new, `200` duplicate, `401` bad signature |
| `GET` | `/events`, `/events/{id}` | events with the state, attempts and result of each action |
| `GET` | `/tasks?open_only=true` | tasks created by rules |
| `POST` | `/tasks/{id}/done` | close a task |
| `POST` | `/worker/run` | run due actions now |
| `GET` | `/reports/daily.csv` | events and action outcomes per day, source and type |
| `GET` | `/health` | status and loaded rules |

## Design

- **FastAPI + Pydantic** for the API and response models; **SQLAlchemy 2** with SQLite locally and PostgreSQL in Docker.
- **Signatures.** HMAC-SHA256 over the raw body, compared in constant time (`hmac.compare_digest`). Request Desk's Java signer and this Python verifier are tested against the same reference value.
- **Exactly-once storage.** `(source, idempotency_key)` is unique in the database, so a webhook delivered twice, even at the same moment, is stored and acted on once.
- **Worker.** Each action runs in its own savepoint, so a failure rolls back only its own changes. Retries wait 30 s, 60 s, 120 s... and stop after `HOOKFLOW_MAX_ATTEMPTS`, keeping the last error for the log.
- **Reports.** pandas joins events with their actions and pivots action states into a daily CSV.

## Tests

```sh
pytest -q          # 13 tests: signatures, idempotency, rules, worker retries and recovery, tasks, CSV
ruff check . && ruff format --check .
```

The notify target is replaced by `httpx.MockTransport`, so tests make no network calls and can make the "chat server" fail on purpose. CI runs the suite on SQLite and on a PostgreSQL service, lints with ruff, and builds the Docker image.

MIT licensed.
