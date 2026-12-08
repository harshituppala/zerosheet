# ZeroSheet

ZeroSheet is a double entry payment ledger, fraud monitor, and dispute settlement console built with PostgreSQL 16, Redis 7 Streams, FastAPI, React, and AWS Terraform.

The name comes from the core accounting rule behind a balance sheet: every dollar leaving one account has to land in another, so total debits and total credits always cancel out to `$0.00` drift. Money is stored strictly as signed 64 bit integers in cents (`BIGINT`), and every transfer, escrow hold, refund, or release commits inside one PostgreSQL transaction.

## How it works

- **Balanced double entry writes**: Every payment writes one transaction row plus matching `DEBIT` and `CREDIT` journal entries across `accounts`, `ledger_transactions`, `ledger_entries`, and `outbox_events`.
- **Deadlock free concurrency**: Transfers lock both participating rows in `accounts` using `SELECT ... FOR UPDATE` sorted by ascending UUID. Even when opposite transfers (`A -> B` and `B -> A`) run at the same time, PostgreSQL never hits a circular wait deadlock.
- **Retry safe idempotency**: Concurrent requests sharing an `Idempotency-Key` serialize on a PostgreSQL transaction advisory lock and compare canonical SHA256 request hashes. Exact retries return the original transaction with zero duplicate charges; altered payloads return `HTTP 409 Conflict`.
- **Step by step disputes with escrow**: Disputes move through an explicit state machine (`OPEN -> EVIDENCE_REQUESTED -> UNDER_REVIEW -> RESOLVED_CUSTOMER_WIN | RESOLVED_MERCHANT_WIN`) with optimistic version checks and a 15 day merchant deadline. Opening a dispute moves funds into escrow, and resolving it either refunds the customer or releases funds back to the merchant as balanced ledger entries.
- **Outbox relay and fraud alerts**: A background worker reads unpublished rows from `outbox_events` with `SELECT ... FOR UPDATE SKIP LOCKED`, publishes them to an `EventBus` (Redis Streams locally, Amazon SQS on AWS), and scores outgoing transfers against sliding window rules (`CARD_TESTING_BURST`, `HIGH_VELOCITY_SPIKE`, `DUPLICATE_AMOUNT_STREAK`). Processed event IDs are recorded in PostgreSQL so redeliveries never create duplicate alerts.
- **Live console and stress simulator**: The React TypeScript frontend lets you inject duplicate retries, network latency, and suspicious spending bursts while watching rolling `p50/p95/p99` confirmation times, real time fraud alerts, account pools, and dispute journal entries update over WebSockets.

## Quick start

Run PostgreSQL 16, Redis 7, the FastAPI server, the outbox/fraud worker, and the React console with Docker Compose:

```bash
docker compose -p zerosheet up -d --build
```

Once the containers are healthy, open:

- Interactive console: `http://localhost:5174`
- API docs (OpenAPI): `http://localhost:8002/docs`
- Health check: `http://localhost:8002/health`
- Live invariants check: `http://localhost:8002/api/v1/ledger/invariants`

## Measured benchmarks

These numbers were recorded by running `backend/scripts/run_benchmarks.py` against the local PostgreSQL 16 and Redis 7 containers on Docker Desktop (ARM64):

| Workload | Requests | Concurrency | Posted | Blocked Replays | Deadlocks | Throughput | p50 | p95 | p99 | Drift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bidirectional contention (`A <-> B`) | 300 | 32 | 300 | 0 | 0 | 862.9 tx/s | 22.10 ms | 103.81 ms | 149.35 ms | $0.00 |
| Idempotency storm (1 shared key) | 50 | 50 | 1 | 49 | 0 | 403.5 tx/s | 64.05 ms | 112.21 ms | 116.65 ms | $0.00 |
| Stress burst (35% retries + fraud) | 200 | 24 | 134 | 66 | 0 | 1026.1 tx/s | 14.87 ms | 68.29 ms | 102.47 ms | $0.00 |

See [docs/invariants_and_benchmarks.md](docs/invariants_and_benchmarks.md) for the exact SQL invariant checks and outbox drain timings, and [docs/architecture.md](docs/architecture.md) for the write path, dispute state machine, and AWS layout.

## Running checks and tests

```bash
make lint         # ruff check across app, tests, and scripts
make typecheck    # mypy --strict across app, tests, and scripts
make test         # unit, integration, and concurrency stress tests
make benchmark    # run live throughput and deadlock benchmarks
make tf-validate  # terraform fmt, init, and validate
```

## Repo layout

```text
backend/
  alembic/          Schema migrations
  app/
    api/            REST endpoints, Pydantic schemas, WebSocket stream
    chaos/          Fault injection settings and concurrent burst runner
    db/             SQLAlchemy 2.0 async engine and ORM tables
    disputes/       Dispute state machine, version checks, escrow postings
    events/         EventBus interface (Redis Streams local, AWS SQS cloud)
    fraud/          Sliding window velocity rules and idempotent consumer
    ledger/         Double entry posting logic, sorted locks, invariant checks
    outbox/         SKIP LOCKED outbox relay
    telemetry/      Rolling latency percentiles and WebSocket fanout
  scripts/          Live benchmark runner
  tests/            Unit, integration, and concurrency stress suites
frontend/           Strict TypeScript React 18 console and Nginx proxy
infra/terraform/    AWS modules (S3 + CloudFront OAC, ECS Fargate, RDS, SQS, CloudWatch)
docs/               Architecture notes and benchmark breakdown
```
