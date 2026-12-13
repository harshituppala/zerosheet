# ZeroSheet

ZeroSheet is a payments ledger I built to answer one question: if a few hundred payments hit the same accounts at the same moment, can I prove afterwards that no money was created or lost?

Every payment is written as a debit and a matching credit, so the sum of all debits minus the sum of all credits should always be exactly zero. ZeroSheet checks that live, while you throw retries, latency and fraud-like bursts at it from a console. The name comes from that check. The sheet should always come out to zero.

It runs on your laptop with Docker Compose. There's Terraform for AWS in the repo too, but I haven't deployed it publicly.

## Try it

You need Docker. Then:

```bash
cp .env.example .env
docker compose -p zerosheet up -d --build
```

Give it a minute for PostgreSQL and the migrations, then open the console at http://localhost:5174.

The stress panel on the right is the fun part. Turn the duplicate rate up, add some injected latency and fire a burst. You'll see latency percentiles move, fraud alerts appear and balances shift, all over a WebSocket. The drift figure at the top is the one that matters, and it should stay at $0.00 whatever you do.

If you'd rather poke the API directly, the OpenAPI docs are at http://localhost:8002/docs, and http://localhost:8002/api/v1/ledger/invariants runs the full set of balance checks on demand.

The demo starts with seeded accounts named after places around St. John's: Quidi Vidi Coffee Co and Cabot Marine Supply as merchants, a handful of customers, a Harbourview clearing account and the Avalon escrow hold that disputes use.

## What happens to one payment

Following a single `POST /api/v1/transfers` through the code is the quickest way to understand the whole thing.

```mermaid
flowchart LR
    UI["React console"] -->|REST and WebSocket| API["FastAPI service"]
    API -->|one transaction: ledger legs, balances, outbox row| PG[("PostgreSQL 16")]
    Relay["Outbox relay"] -->|SKIP LOCKED| PG
    Relay -->|transfer.posted| Bus["Event bus: Redis Streams locally, SQS on AWS"]
    Bus --> Fraud["Fraud rules worker"]
    Fraud -->|alerts, processed events| PG
```

The request has to carry an `Idempotency-Key` header. [`ledger/service.py`](backend/app/ledger/service.py) validates the basics first: the amount is a positive integer number of cents (floats and booleans are rejected), the currency is a three-letter code, and the two accounts are different.

Then it takes a PostgreSQL advisory lock on a hash of the idempotency key. Any other request with the same key now waits here. Once it has the lock, it looks for an existing transaction with that key. If it finds one and the payload hash matches, it returns the original receipt with `200` and `replayed: true`. If the key was reused with a different payload, that's a `409`.

For a new payment, it locks the two account rows with `SELECT ... FOR UPDATE`, always in ascending ID order. It works out both new balances, refuses to take an asset account below zero, and writes four things in one database transaction: the transaction row, the debit entry, the credit entry and an `outbox_events` row describing what happened. Then it commits and returns `201`.

Nothing has talked to Redis yet. The [outbox relay](backend/app/outbox/relay.py) polls for unpublished rows, claims a batch with `FOR UPDATE SKIP LOCKED` so two relays never grab the same row, publishes them and marks them sent. The [fraud worker](backend/app/fraud/engine.py) consumes `transfer.posted` events, looks back over the sending account's recent transfers and raises alerts.

That split is deliberate. Money moves synchronously, inside the request. Everything that reacts to money moving happens afterwards, from the outbox. A slow fraud check can't hold up a payment, and a payment that committed can't skip the fraud check.

## Four ways this could have gone wrong

The core of the project is the handful of concurrency problems that a naive ledger gets wrong. Each one has a test in [`tests/stress`](backend/tests/stress/test_concurrency_stress.py) that fails if I break the fix.

The first is two people paying each other at the same time. If A pays B while B pays A, and each transaction locks its source account first, they can each end up holding one lock and waiting for the other. Sorting the two account IDs and always locking the smaller one first means there's no way to form that cycle. In the A ⇄ B benchmark below, 300 opposing transfers at a concurrency of 32 produce zero deadlocks.

The second is retries that land in the same millisecond. A mobile client on a bad connection will retry, and sometimes the retries arrive together. "Check if the key exists, then insert" looks safe but races, because both requests can pass the check before either inserts. A unique constraint on the key would stop the second insert, but then the client gets an error for a payment that actually went through. The advisory lock fixes both. The second request waits, finds the first one's result and replays it. Fifty identical requests post one payment and replay the other forty-nine.

The third is events getting lost or invented. If the request handler published to Redis directly, a crash between commit and publish would lose the event, and publishing before commit would announce payments that then rolled back. Writing the event to the outbox in the same transaction as the money means the two can't disagree. On the consuming side, the worker records each event ID in `processed_events` before acting, and fraud alerts are unique per transaction and rule, so a worker that crashes halfway and gets the event again doesn't double up.

The fourth is two people settling the same dispute. A dispute goes `OPEN → EVIDENCE_REQUESTED → UNDER_REVIEW` and ends as a customer win or a merchant win ([`disputes/machine.py`](backend/app/disputes/machine.py)). Opening one moves the money into the escrow account. Every change locks the dispute row and checks that the transition is still legal, so when a reviewer and the 15-day expiry job race for the same claim, whoever comes second finds it already settled and gets a `409`. Callers can also send the version they last saw, and a stale version is rejected the same way. A dispute that runs out its 15 days without a decision resolves in the customer's favour.

## The fraud rules

The rules are deliberately simple sliding windows over one account's outgoing transfers. The thresholds sit at the top of [`fraud/engine.py`](backend/app/fraud/engine.py).

| Rule | Fires when | Severity |
| --- | --- | --- |
| Card testing | 5 or more transfers of $5.00 or less within 60 seconds | High |
| Velocity spike | 10 or more transfers of any size within 60 seconds | Critical |
| Repeated amount | 3 or more transfers of the exact same amount within 120 seconds | Medium |

They're there to give the outbox something real to do, and to show alerts arriving live in the console. A real fraud system would weigh many more signals than this.

## How sure am I that it balances?

`GET /api/v1/ledger/invariants` runs six checks straight against the tables ([`ledger/invariants.py`](backend/app/ledger/invariants.py)):

1. Total debits equal total credits across every entry.
2. Every transaction has at least two entries, and its own debits equal its credits.
3. Every account's stored balance equals the sum of its entries.
4. No asset account is below zero.
5. No idempotency key appears on more than one transaction.
6. The sum of all account balances is zero.

The stress tests run them at the end of every scenario. [`docs/invariants_and_benchmarks.md`](docs/invariants_and_benchmarks.md) has the SQL and a longer explanation of each.

## Numbers

These come from `make benchmark` against the local Compose stack on an ARM64 Mac:

| Workload | Requests | Concurrency | Posted | Replayed | Deadlocks | Throughput | p95 | Drift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A ⇄ B contention | 300 | 32 | 300 | 0 | 0 | 862.9 tx/s | 103.8 ms | $0.00 |
| One idempotency key | 50 | 50 | 1 | 49 | 0 | 403.5 tx/s | 112.2 ms | $0.00 |
| Mixed burst, 35% retries | 200 | 24 | 134 | 66 | 0 | 1026.1 tx/s | 68.3 ms | $0.00 |

They show the invariants holding under contention on one machine. They say very little about how this would behave as a production service.

## Reading the code

If you want to read it rather than run it, this order makes the most sense:

1. [`backend/app/ledger/service.py`](backend/app/ledger/service.py) for the posting path described above. It's about 230 lines and everything else hangs off it.
2. [`backend/app/ledger/types.py`](backend/app/ledger/types.py) for the balance arithmetic and the error types the API maps to status codes.
3. [`backend/app/outbox/relay.py`](backend/app/outbox/relay.py) and [`backend/app/events/bus.py`](backend/app/events/bus.py) for how events leave the database.
4. [`backend/app/fraud/engine.py`](backend/app/fraud/engine.py), where the rules are a pure function and the consumer around them is the part that deals with redelivery.
5. [`backend/app/disputes/`](backend/app/disputes) for the state machine and the escrow postings.
6. [`backend/tests/stress/test_concurrency_stress.py`](backend/tests/stress/test_concurrency_stress.py) to see each of the four problems above being provoked on purpose.

[`docs/architecture.md`](docs/architecture.md) walks through one transfer step by step with the actual SQL.

## Checks

```bash
make lint         # ruff
make typecheck    # mypy --strict
make test         # unit, integration and concurrency tests (needs the Compose stack)
make benchmark    # the table above
make tf-validate  # terraform fmt and validate
```

On every push, CI runs ruff, mypy, the migrations and the full test suite, builds the frontend and checks the Terraform formatting ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Configuration

Everything is read from `.env`. `.env.example` has working values for Compose.

| Variable | What it controls |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string |
| `REDIS_URL` | Redis, used for streams and for pushing live updates to the console |
| `EVENT_BUS_BACKEND` | `redis` locally, `sqs` on AWS. Ledger and fraud code don't change. |
| `SQS_QUEUE_URL`, `AWS_REGION` | Only read when the bus is SQS |
| `OUTBOX_POLL_INTERVAL_SECONDS` | How often the relay looks for new events |
| `SLA_CHECK_INTERVAL_SECONDS` | How often the worker expires overdue disputes |
| `CORS_ORIGINS` | Origins allowed to call the API |

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/api/v1/transfers` | Post a transfer. Needs an `Idempotency-Key` header. |
| `GET` | `/api/v1/accounts` | Balances |
| `GET` | `/api/v1/transactions` | Recent transactions |
| `GET` | `/api/v1/ledger/invariants` | Run the six checks |
| `GET` | `/api/v1/disputes`, `/api/v1/disputes/{id}` | List or read disputes |
| `POST` | `/api/v1/disputes/{id}/request-evidence`, `/submit-evidence`, `/resolve` | Move a dispute along |
| `GET` | `/api/v1/fraud/alerts` | Alerts raised by the worker |
| `GET`, `POST` | `/api/v1/chaos/config` | Read or change injected latency and retry rates |
| `POST` | `/api/v1/chaos/burst` | Fire a burst of concurrent transfers |
| `WS` | `/ws/metrics` | The live feed the console listens to |

## AWS

[`infra/terraform/`](infra/terraform) describes the setup I'd use: the console in a private S3 bucket behind CloudFront, the API and worker on ECS Fargate behind a load balancer, encrypted RDS PostgreSQL in private subnets, SQS with a dead-letter queue in place of Redis Streams, and CloudWatch logs and alarms.

```bash
cd infra/terraform
terraform init
terraform plan -var-file=your.tfvars
```

It passes `terraform validate`, but I haven't applied it, so there's no live demo.

## What I'd fix next

ZeroSheet is a working local system built to explore correctness under concurrency. It isn't something to put real money through, and these are the gaps I know about:

- There's no authentication. Anyone who can reach the API can move money between the demo accounts.
- `processed_events` is keyed on the event ID alone. That's fine with one consumer, but a second consumer of the same events would see them as already handled. It should be keyed on the event and the consumer together.
- The relay retries a failing event on every poll, with no backoff and no limit. On AWS the SQS dead-letter queue catches poison messages after they're published, but locally a broken event would be retried forever.
- The invariant checks scan whole tables. That's instant with demo data and would need to become incremental with real volume.
- Chaos settings live in memory in the API process, so they reset on restart and wouldn't be shared between replicas.

## License

MIT. See [LICENSE](LICENSE).
