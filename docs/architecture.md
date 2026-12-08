# ZeroSheet Architecture

## The core tradeoff: synchronous money writes, asynchronous side effects

Payment systems run into trouble when they mix two very different kinds of work inside one request path: moving money (which must be strictly consistent and atomic) and reacting to money movement (fraud scoring, live metrics, alerts, notifications).

ZeroSheet draws a hard line between the two:

- **Synchronous write path (PostgreSQL 16)**: Every balance update, journal entry, dispute state transition, and outbox record commits inside a single ACID transaction. If anything fails, nothing moves.
- **Asynchronous read and reaction path (Outbox + EventBus)**: A separate worker polls unpublished rows from PostgreSQL and pushes them onto an `EventBus`. Locally, that bus is Redis 7 Streams paired with Redis Pub/Sub for live console updates. On AWS, setting `EVENT_BUS_BACKEND=sqs` swaps the bus implementation to Amazon SQS without changing a line of ledger or fraud logic.

```mermaid
flowchart LR
    UI["React Console (Nginx / CloudFront)"]
    API["FastAPI Service (REST + WebSocket)"]
    PG[("PostgreSQL 16 (Ledger, Disputes, Outbox, Fraud)")]
    RELAY["Outbox Relay Worker (SKIP LOCKED)"]
    BUS["EventBus (Redis Streams / Amazon SQS)"]
    FRAUD["Fraud Velocity Engine (Idempotent Consumer)"]
    PUBSUB["Redis Pub/Sub Realtime Channel"]

    UI -->|"HTTP REST /api/v1/*"| API
    UI <-->|"WebSocket /ws/metrics"| API
    API -->|"Atomic ACID Write + Outbox Insert"| PG
    RELAY -->|"Poll FOR UPDATE SKIP LOCKED"| PG
    RELAY -->|"Publish transfer.posted"| BUS
    BUS -->|"Consume Group"| FRAUD
    FRAUD -->|"Write fraud_alerts + processed_events"| PG
    FRAUD -->|"Publish Alert Frame"| PUBSUB
    PUBSUB -->|"Fanout to Connected Clients"| API
```

Keeping fraud scoring off the checkout transaction means a spike in alert volume or a slow downstream consumer never blocks a transfer from committing, while the transactional outbox guarantees that every committed transfer will still be scored.

## Walkthrough of a single transfer

Every payment passes through the same lock sequence inside one PostgreSQL transaction. The order of operations matters:

1. **Strict boundary validation**: Confirm `amount_cents` is a positive integer (rejecting floats and booleans), source and destination account IDs differ, and currencies match.
2. **Canonical payload digest**: Serialize the transfer fields into a deterministic JSON representation and compute its SHA256 hash. This hash catches a caller reusing an `Idempotency-Key` with a different amount or recipient.
3. **Serialize retries on the key**: Acquire `pg_advisory_xact_lock(hashtextextended(idempotency_key, 0))`. Two identical retries arriving in the same millisecond will not race past a `SELECT` check; the second request waits briefly until the first commits or rolls back, then reads the committed row.
4. **Idempotency lookup**: Query `ledger_transactions` by `idempotency_key`.
   - Same key + same SHA256 hash: return the stored transaction immediately (`replayed=true`, HTTP `200`) without touching account balances.
   - Same key + different SHA256 hash: reject with `HTTP 409 Conflict` so a buggy client cannot silently overwrite or re-run a payment under an old key.
5. **Sorted row locking**: Lock both participating rows in `accounts` using `SELECT ... WHERE id IN (...) ORDER BY id ASC FOR UPDATE`. Because every transaction acquires account locks in the exact same ascending UUID order, two opposing transfers (`A -> B` and `B -> A`) cannot form a circular wait. PostgreSQL never has to abort a transaction for a deadlock.
6. **Balance guard**: If the debited account has `allow_negative = false`, verify `balance_cents >= amount_cents`. The database also enforces `ck_accounts_non_negative_balance` as a backstop so a bug in application code still cannot push an asset account below zero.
7. **Atomic journal and outbox insert**: Insert one row into `ledger_transactions`, two matching rows (`DEBIT` and `CREDIT`) into `ledger_entries`, update both `accounts.balance_cents` and `accounts.version`, and insert an unpublished event row into `outbox_events`.
8. **Commit**: PostgreSQL commits the money movement and the outbox event together. If the transaction rolls back, no phantom event can ever leak into the fraud pipeline.

## Outbox relay, crash recovery, and idempotent fraud scoring

Dual-writing to PostgreSQL and a message broker from an HTTP handler always leaves a failure window: if the API crashes after committing to PostgreSQL but before publishing to Redis or SQS, the event disappears.

The outbox worker closes that window:

- The relay selects unpublished rows with `SELECT ... FROM outbox_events WHERE published_at IS NULL ORDER BY id ASC LIMIT ... FOR UPDATE SKIP LOCKED`. `SKIP LOCKED` lets multiple worker replicas pull distinct batches in parallel without stepping on each other.
- If the worker crashes right after publishing to Redis Streams or SQS but before committing `published_at`, the next poll simply re-publishes the row (at-least-once delivery).
- On the consumer side, the fraud engine records every handled event ID in `processed_events` and enforces a unique `(transaction_id, rule_code)` key on `fraud_alerts`. Redeliveries become harmless no-ops instead of duplicate alerts.
- Three sliding-window rules inspect each outgoing transfer: `CARD_TESTING_BURST` (rapid small charges), `HIGH_VELOCITY_SPIKE` (sudden surge in transfer count), and `DUPLICATE_AMOUNT_STREAK` (repeated identical amounts in a short window).

## Dispute lifecycle and escrow accounting

Disputes are modeled as an explicit state machine backed by real ledger entries rather than a mutable status column with manual balance edits.

When a customer disputes a payment, ZeroSheet does not mutate the original `TRANSFER` row. Instead, it posts a new balanced `DISPUTE_HOLD` transaction that debits the merchant and credits the dedicated `escrow:avalon_hold` account. While the case is open, those funds sit visibly in escrow and remain accounted for on the balance sheet.

```mermaid
stateDiagram-v2
    [*] --> OPEN: open_dispute (DEBIT Merchant / CREDIT Escrow)
    OPEN --> EVIDENCE_REQUESTED: request_evidence
    OPEN --> RESOLVED_CUSTOMER_WIN: resolve or 15d SLA expiry (DEBIT Escrow / CREDIT Customer)
    OPEN --> RESOLVED_MERCHANT_WIN: resolve (DEBIT Escrow / CREDIT Merchant)
    EVIDENCE_REQUESTED --> UNDER_REVIEW: submit_evidence
    EVIDENCE_REQUESTED --> RESOLVED_CUSTOMER_WIN: resolve or 15d SLA expiry (DEBIT Escrow / CREDIT Customer)
    UNDER_REVIEW --> RESOLVED_CUSTOMER_WIN: resolve (DEBIT Escrow / CREDIT Customer)
    UNDER_REVIEW --> RESOLVED_MERCHANT_WIN: resolve (DEBIT Escrow / CREDIT Merchant)
    RESOLVED_CUSTOMER_WIN --> [*]
    RESOLVED_MERCHANT_WIN --> [*]
```

Two details keep dispute handling safe under concurrent operator traffic:

- **Optimistic version locking**: Every state transition requires the caller's `expected_version`. If two support agents click resolve at the same moment, one commits and increments `version`, while the second gets `HTTP 409 Conflict` instead of double-refunding from escrow.
- **15-day merchant SLA**: Each dispute records an `sla_deadline_at` 15 days out. If a merchant fails to respond in time, the dispute automatically resolves as `RESOLVED_CUSTOMER_WIN` and posts a balanced `DISPUTE_REVERSAL` (`DEBIT Escrow / CREDIT Customer`). When the merchant wins, ZeroSheet posts `DISPUTE_RELEASE` (`DEBIT Escrow / CREDIT Merchant`). Either way, the escrow hold returns to `$0.00` for that case.

## AWS infrastructure layout

The Terraform configuration under `infra/terraform/` is split into five focused modules so networking, compute, data, messaging, and alerts can be reviewed independently:

- `modules/frontend_cdn`: Private S3 bucket with public access blocked, CloudFront Origin Access Control (OAC) serving the React bundle, and `/api/*` routing to the backend Application Load Balancer.
- `modules/backend_service`: Immutable ECR repository, ECS Fargate cluster running separate `api` and `worker` services in private subnets, an Application Load Balancer checking `/health`, and least-privilege IAM roles scoped to the SQS queue ARN.
- `modules/database`: Encrypted multi-AZ RDS PostgreSQL 16 instance in private subnets accepting traffic only from ECS task security groups.
- `modules/messaging`: Encrypted Amazon SQS queue paired with a Dead Letter Queue triggered after 5 failed receives.
- `modules/observability`: CloudWatch log groups for API and worker tasks, paired with alarms on SQS dead-letter depth, RDS CPU, and ECS CPU.
