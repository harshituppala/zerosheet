# ZeroSheet

Every accounting balance sheet lives by one rule: every dollar leaving one account has to land in another, so total debits minus total credits always equals `$0.00`. **ZeroSheet** is a double-entry payment ledger, real-time fraud monitor, and dispute settlement console built around that exact invariant, powered by PostgreSQL 16, Redis 7 Streams, FastAPI, React, and AWS Terraform.

If you can run hundreds of opposing transfers, duplicate mobile retries, and concurrent chargeback resolutions at the same time and still finish with `$0.00` drift across every account and journal row, your ledger is doing its job.

## Where this gets used in the real world

Systems built on this pattern sit behind almost every product that holds or moves customer funds:

- **Payment processors and card networks**: Recording every authorization, capture, refund, and settlement leg without losing pennies during traffic spikes or retry storms.
- **Digital banks and consumer wallets**: Keeping real-time balances synchronized with an immutable audit trail so customers can never overdraft an asset account or spend the same deposit twice.
- **Ride-sharing and multi-party marketplaces**: Holding buyer funds in an escrow account until a trip finishes or an order is delivered, then releasing exact splits to drivers, sellers, or platform fees.
- **Chargeback and dispute operations**: Freezing disputed funds out of a merchant's balance while evidence is gathered, tracking response deadlines, and settling refunds or releases as auditable entries.

## Why it helps

- **No silent penny drift**: Storing balances in floating-point numbers eventually produces rounding errors that break end-of-day reconciliation. ZeroSheet stores all money as signed 64-bit integer cents (`BIGINT`) and writes balanced `DEBIT` and `CREDIT` legs inside a single database transaction.
- **No double charges on flaky networks**: When a mobile app loses signal at checkout or a payment webhook fires twice, retrying the request returns the original receipt instead of charging the customer again.
- **Fraud caught before a burst drains an account**: Suspicious patterns like rapid micro-charge card testing, sudden velocity spikes, or repeated identical amounts are flagged in milliseconds without slowing down checkout writes.
- **Auditable disputes instead of manual SQL fixes**: Support teams move claims through a guided workflow with an escrow hold, merchant proof collection, and an automatic 15-day response deadline, leaving a complete journal trail for every cent.

## What is technically hard under the hood

Building a toy ledger that works one request at a time is easy. Keeping the books balanced under high concurrency, network retries, and process crashes takes five specific mechanisms:

1. **Single-transaction integer accounting (`BIGINT`)**: Every transfer, escrow hold, refund, and release inserts one `ledger_transactions` row, paired `DEBIT` and `CREDIT` rows in `ledger_entries`, account balance updates with version increments, and an outbox row in one atomic PostgreSQL transaction. Floats and booleans are rejected at the boundary, and a database `CHECK` constraint prevents non-clearing asset accounts from going negative.
2. **Deadlock-free lock ordering**: When transfer `A -> B` and opposing transfer `B -> A` run simultaneously, naive row locking creates a classic circular wait deadlock. ZeroSheet locks participating rows with `SELECT ... FOR UPDATE` sorted by ascending account UUID, eliminating cycles. Under 300 opposing transfers at concurrency 32, it posts all 300 at `862.9 tx/s` with `0` deadlocks.
3. **Advisory-locked `Idempotency-Key` guard**: Checking a table before inserting still races when 50 identical retries land in the same millisecond. ZeroSheet hashes the canonical transfer payload with SHA256 and acquires `pg_advisory_xact_lock` on the key before touching account rows. In a 50-way concurrent retry storm, `1` payment posts, `49` receive the original transaction as safe replays, and any retry with an altered payload is rejected with `HTTP 409 Conflict`.
4. **Transactional Outbox and idempotent fraud scoring**: Publishing directly to a message broker inside a request handler risks losing events on crash or emitting phantom events after a rollback. ZeroSheet writes events to `outbox_events` inside the ledger transaction. A background worker claims batches with `SELECT ... FOR UPDATE SKIP LOCKED`, publishes them to an `EventBus` (Redis Streams locally, Amazon SQS on AWS), and evaluates sliding-window fraud rules (`CARD_TESTING_BURST`, `HIGH_VELOCITY_SPIKE`, `DUPLICATE_AMOUNT_STREAK`). A `processed_events` table and unique `(transaction_id, rule_code)` keys guarantee crash recovery with zero lost events and zero duplicate alerts.
5. **Optimistic version-locked dispute state machine**: Disputes transition strictly along `OPEN -> EVIDENCE_REQUESTED -> UNDER_REVIEW -> RESOLVED_CUSTOMER_WIN | RESOLVED_MERCHANT_WIN`. Every mutation verifies the caller's expected `version` so two reviewers (or a reviewer and the 15-day SLA auto-expiry check) cannot double-settle a claim. Opening a dispute debits the merchant into `escrow:avalon_hold`; resolution either refunds the customer or releases the hold back to the merchant.

## Measured benchmarks

Recorded with `backend/scripts/run_benchmarks.py` against local PostgreSQL 16 and Redis 7 containers on Docker Desktop (ARM64):

| Workload | Requests | Concurrency | Posted | Blocked Replays | Deadlocks | Throughput | p50 | p95 | p99 | Drift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bidirectional contention (`A <-> B`) | 300 | 32 | 300 | 0 | 0 | 862.9 tx/s | 22.10 ms | 103.81 ms | 149.35 ms | $0.00 |
| Idempotency storm (1 shared key) | 50 | 50 | 1 | 49 | 0 | 403.5 tx/s | 64.05 ms | 112.21 ms | 116.65 ms | $0.00 |
| Stress burst (35% retries + fraud) | 200 | 24 | 134 | 66 | 0 | 1026.1 tx/s | 14.87 ms | 68.29 ms | 102.47 ms | $0.00 |

See [docs/architecture.md](docs/architecture.md) for the write path, dispute state machine, and AWS Terraform layout, and [docs/invariants_and_benchmarks.md](docs/invariants_and_benchmarks.md) for the six SQL invariant checks, test suite breakdown, and outbox drain timings.

## Quick start

Start PostgreSQL 16, Redis 7, the FastAPI service, the outbox/fraud worker, and the React console with Docker Compose:

```bash
docker compose -p zerosheet up -d --build
```

Once the containers are healthy, open:

- Interactive console: `http://localhost:5174`
- API docs (OpenAPI): `http://localhost:8002/docs`
- Health check: `http://localhost:8002/health`
- Live invariants check: `http://localhost:8002/api/v1/ledger/invariants`

Inside the console, use the stress simulator to inject duplicate retries, network latency, and suspicious spending bursts while watching rolling `p50/p95/p99` latency, fraud alerts, account pools, and dispute journal entries update live over WebSockets.

## Verification

```bash
make lint         # ruff check across app, tests, and scripts
make typecheck    # mypy --strict across app, tests, and scripts
make test         # 22 unit, integration, and concurrency stress tests
make benchmark    # run live throughput, contention, and outbox benchmarks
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
    fraud/          Sliding-window velocity rules and idempotent consumer
    ledger/         Double-entry posting logic, sorted locks, invariant checks
    outbox/         SKIP LOCKED outbox relay
    telemetry/      Rolling latency percentiles and WebSocket fanout
  scripts/          Live benchmark runner
  tests/            Unit, integration, and concurrency stress suites
frontend/           Strict TypeScript React 18 console and Nginx proxy
infra/terraform/    AWS modules (S3 + CloudFront OAC, ECS Fargate, RDS, SQS, CloudWatch)
docs/               Architecture notes, invariants, and benchmark breakdown
```
