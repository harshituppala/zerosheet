# ZeroSheet

A payments ledger that never loses or double-counts a cent, even when many payments hit it at the same moment.

Under the hood it's a double-entry ledger with fraud rules and chargeback handling, built around one rule: however much concurrent traffic hits it, total debits minus total credits ends at exactly $0.00. It runs locally with Docker Compose and ships with Terraform for AWS.

## Running it

```bash
cp .env.example .env
docker compose -p zerosheet up -d --build
```

When the containers are healthy:

| What | Where |
| --- | --- |
| Console | http://localhost:5174 |
| API docs (OpenAPI) | http://localhost:8002/docs |
| Live invariant check | http://localhost:8002/api/v1/ledger/invariants |

The console's stress panel fires duplicate retries, injected latency and suspicious spending bursts. Latency percentiles, fraud alerts, balances and dispute entries update over a WebSocket.

## How it fits together

```mermaid
flowchart LR
    UI["React console"] -->|REST and WebSocket| API["FastAPI service"]
    API -->|one transaction: ledger legs, balances, outbox row| PG[("PostgreSQL 16")]
    Relay["Outbox relay"] -->|SKIP LOCKED| PG
    Relay -->|transfer.posted| Bus["Event bus: Redis Streams locally, SQS on AWS"]
    Bus --> Fraud["Fraud rules worker"]
    Fraud -->|alerts, processed events| PG
```

Money moves synchronously. Everything that reacts to money moving (fraud scoring, live metrics, alerts) happens asynchronously from the outbox. A slow fraud check can never hold up a payment, and every committed payment still gets scored.

## The parts that were hard

**Opposing transfers deadlock.** If A pays B while B pays A, naive row locking gives you a circular wait. Every posting locks its accounts with `SELECT ... FOR UPDATE` in ascending ID order, so there is no cycle to form.

**Retries arrive at the same millisecond.** Checking for an existing idempotency key before inserting still races. ZeroSheet takes `pg_advisory_xact_lock` on a hash of the key before it touches any account row. Fifty identical requests post one payment, the other forty-nine get the original receipt back, and a retry with a changed payload gets `409 Conflict`.

**Events can't be lost or invented.** Publishing to a broker from the request handler loses events on a crash and emits phantom ones after a rollback. Instead, each transfer writes an `outbox_events` row in the same transaction. A worker claims batches with `SKIP LOCKED` and publishes them. A `processed_events` table and a unique key per transaction and rule mean a crashed worker can restart without duplicate alerts.

**Two reviewers, one dispute.** Disputes go `OPEN → EVIDENCE_REQUESTED → UNDER_REVIEW → RESOLVED`. Every change checks the version the caller last saw, so a reviewer and the 15-day expiry job can't both settle the same claim. Opening a dispute moves the funds into an escrow account until it resolves.

## Design decisions

- **Integer cents everywhere.** Amounts are `BIGINT` cents. Floats are rejected at the API boundary, and a `CHECK` constraint stops asset accounts going negative.
- **PostgreSQL as the source of truth.** One database with strong transactions is easier to reason about than a ledger split across services. Redis and SQS only carry copies of events.
- **Advisory lock for idempotency.** A unique constraint alone would reject the duplicate, but the caller would get an error instead of the original receipt. The lock lets the second request wait and then replay the first result.
- **Swappable event bus.** `EVENT_BUS_BACKEND` switches between Redis Streams and SQS without touching ledger or fraud code.

More detail, including a step-by-step walkthrough of one transfer, is in [docs/architecture.md](docs/architecture.md). The six SQL invariant checks are in [docs/invariants_and_benchmarks.md](docs/invariants_and_benchmarks.md).

## API

| Method | Path | What it does |
| --- | --- | --- |
| `POST` | `/api/v1/transfers` | Post a transfer. Requires an `Idempotency-Key`. |
| `GET` | `/api/v1/accounts` | Account balances |
| `GET` | `/api/v1/transactions` | Recent transactions |
| `GET` | `/api/v1/ledger/invariants` | Run the balance checks live |
| `GET` | `/api/v1/disputes`, `/api/v1/disputes/{id}` | List or read disputes |
| `POST` | `/api/v1/disputes/{id}/request-evidence`, `/submit-evidence`, `/resolve` | Move a dispute through its states |
| `GET` | `/api/v1/fraud/alerts` | Fraud alerts raised by the worker |
| `GET`, `POST` | `/api/v1/chaos/config` | Read or set injected latency and retry rates |
| `POST` | `/api/v1/chaos/burst` | Fire a burst of concurrent transfers |
| `WS` | `/ws/metrics` | Live latency, alerts and balances for the console |

The full schema is at `/docs` when the API is running.

## Configuration

Set in `.env` (see `.env.example`):

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string |
| `REDIS_URL` | Redis for streams and live updates |
| `EVENT_BUS_BACKEND` | `redis` locally, `sqs` on AWS |
| `SQS_QUEUE_URL`, `AWS_REGION` | Used when the bus is SQS |
| `OUTBOX_POLL_INTERVAL_SECONDS` | How often the relay looks for new events |
| `SLA_CHECK_INTERVAL_SECONDS` | How often expired disputes are closed |
| `CORS_ORIGINS` | Origins allowed to call the API |

## Benchmarks

Run with `make benchmark` against the local Compose stack on an ARM64 Mac.

| Workload | Requests | Concurrency | Posted | Replayed | Deadlocks | Throughput | p95 | Drift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A ⇄ B contention | 300 | 32 | 300 | 0 | 0 | 862.9 tx/s | 103.8 ms | $0.00 |
| One idempotency key | 50 | 50 | 1 | 49 | 0 | 403.5 tx/s | 112.2 ms | $0.00 |
| Mixed burst, 35% retries | 200 | 24 | 134 | 66 | 0 | 1026.1 tx/s | 68.3 ms | $0.00 |

These are single-machine numbers. They show the invariants hold under contention. They don't tell you much about production capacity.

## Tests and checks

```bash
make lint         # ruff
make typecheck    # mypy --strict
make test         # unit, integration and concurrency tests
make benchmark    # the table above
make tf-validate  # terraform fmt and validate
```

CI runs lint, strict type checks, migrations, the full test suite, a frontend build and a Terraform format check on every push ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

## Deploying to AWS

`infra/terraform/` has five modules: `frontend_cdn` (private S3 behind CloudFront), `backend_service` (ECS Fargate for the API and worker, behind a load balancer), `database` (encrypted RDS PostgreSQL in private subnets), `messaging` (SQS with a dead-letter queue) and `observability` (CloudWatch logs and alarms).

```bash
cd infra/terraform
terraform init
terraform plan -var-file=your.tfvars
```

The Terraform validates but isn't deployed publicly, so there's no live demo yet.

## Layout

```text
backend/app/ledger/     postings, lock ordering, idempotency, invariant queries
backend/app/outbox/     SKIP LOCKED relay
backend/app/fraud/      sliding-window rules and idempotent consumer
backend/app/disputes/   state machine and escrow postings
backend/app/chaos/      fault injection for the stress panel
frontend/               React console behind Nginx
infra/terraform/        AWS modules
docs/                   architecture notes and invariant checks
```

## Status

A working local system with tests and benchmarks, built to explore how payment ledgers stay correct under concurrency. It has no authentication and uses seeded demo accounts, so it isn't meant to hold real money.

## License

MIT. See [LICENSE](LICENSE).
