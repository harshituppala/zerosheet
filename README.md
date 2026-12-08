# LedgerPulse

LedgerPulse is a real time double entry payment, fraud velocity, and dispute settlement system backed by PostgreSQL 16, Redis 7 Streams, FastAPI, React, and modular AWS Terraform infrastructure. Every monetary figure is stored as a signed 64 bit integer in minor units (`BIGINT` cents), and every financial mutation executes inside an atomic PostgreSQL transaction.

## Core Capabilities

- **Double Entry Accounting Engine**: Atomic balanced `DEBIT` and `CREDIT` postings across `accounts`, `ledger_transactions`, `ledger_entries`, and `outbox_events` managed via Alembic migrations.
- **Deadlock Free Row Locking**: Acquires `SELECT ... FOR UPDATE` locks in ascending account UUID order so opposing concurrent transfers (`A -> B` and `B -> A`) never deadlock.
- **Strict Idempotency Guard**: Serializes concurrent retries per `Idempotency-Key` with PostgreSQL transaction advisory locks and verifies canonical SHA256 payload hashes. Exact replays return the original transaction with zero duplicate postings; mismatched payloads return `HTTP 409 Conflict`.
- **Dispute State Machine with Escrow Accounting**: Explicit transitions (`OPEN -> EVIDENCE_REQUESTED -> UNDER_REVIEW -> RESOLVED_CUSTOMER_WIN | RESOLVED_MERCHANT_WIN`) with optimistic `version` checks, 15 day SLA automatic expiry, and balanced `DISPUTE_HOLD`, `DISPUTE_REVERSAL`, and `DISPUTE_RELEASE` postings.
- **Transactional Outbox and Fraud Velocity Engine**: Dedicated worker relays unpublished `outbox_events` via `SELECT ... FOR UPDATE SKIP LOCKED` to an abstract `EventBus` (`RedisStreamsEventBus` locally, `SqsEventBus` on AWS) and evaluates sliding window fraud rules (`CARD_TESTING_BURST`, `HIGH_VELOCITY_SPIKE`, `DUPLICATE_AMOUNT_STREAK`) with idempotent event consumption.
- **Interactive Fault Injection Console**: React 18 TypeScript console exposing live ledger conservation verification, interactive duplicate webhook and latency fault injection, rolling `p50/p95/p99` WebSocket charts, live fraud alerts, and a dispute resolution workbench.

## Quick Start

Start PostgreSQL 16, Redis 7, FastAPI, the outbox and fraud worker, and the Nginx frontend console:

```bash
docker compose -p ledger-pulse up -d --build
```

Service endpoints:

- Interactive Console: `http://localhost:5174`
- Backend API and OpenAPI Docs: `http://localhost:8002/docs`
- Health Check: `http://localhost:8002/health`
- Ledger Invariants Proof: `http://localhost:8002/api/v1/ledger/invariants`

## Measured Benchmark Summary

Captured via `backend/scripts/run_benchmarks.py` against live PostgreSQL 16 and Redis 7 containers on Docker Desktop (ARM64):

| Workload | Requests | Concurrency | Posted | Blocked Replays | Deadlocks | Throughput | p50 | p95 | p99 | Drift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bidirectional Contention (`A <-> B`) | 300 | 32 | 300 | 0 | 0 | 862.9 tx/s | 22.10 ms | 103.81 ms | 149.35 ms | $0.00 |
| Idempotency Storm (1 shared key) | 50 | 50 | 1 | 49 | 0 | 403.5 tx/s | 64.05 ms | 112.21 ms | 116.65 ms | $0.00 |
| Chaos Burst (35% dupes + fraud burst) | 200 | 24 | 134 | 66 | 0 | 1026.1 tx/s | 14.87 ms | 68.29 ms | 102.47 ms | $0.00 |

Full methodology, invariants SQL checks, and outbox drain timings are documented in [docs/invariants_and_benchmarks.md](docs/invariants_and_benchmarks.md). System topology and state transitions are documented in [docs/architecture.md](docs/architecture.md).

## Verification Commands

```bash
make lint
make typecheck
make test
make benchmark
make tf-validate
```

## Project Structure

```text
backend/
  alembic/                Database schema migrations
  app/
    api/                  FastAPI routes, Pydantic v2 schemas, WebSocket stream
    chaos/                Fault injection config and concurrent stress burst runner
    db/                   SQLAlchemy 2.0 async engine and ORM models
    disputes/             Dispute state machine, optimistic locking, escrow settlement
    events/               EventBus interface with Redis Streams and AWS SQS adapters
    fraud/                Sliding window velocity rules and idempotent event consumer
    ledger/               Double entry posting engine, sorted locking, invariant checks
    outbox/               SKIP LOCKED transactional outbox relay
    telemetry/            Rolling percentile recorder and WebSocket fanout hub
  scripts/                Live benchmark runner
  tests/                  Unit, integration, and concurrency stress test suites
frontend/                 Strict TypeScript React 18 console and Nginx proxy
infra/terraform/          Modular AWS IaC (S3 + CloudFront OAC, ECS Fargate, RDS, SQS, CloudWatch)
docs/                     Architecture diagrams and measured benchmark report
```
