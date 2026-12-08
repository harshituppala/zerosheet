# LedgerPulse Architecture

## System Topology

LedgerPulse separates synchronous ACID settlement writes from asynchronous event delivery and fraud scoring using the transactional outbox pattern. Local execution uses Redis Streams and Redis Pub/Sub; AWS deployment swaps the event bus adapter to Amazon SQS via `EVENT_BUS_BACKEND=sqs`.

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

## Atomic Double Entry Write Path

Every transfer executes inside a single PostgreSQL transaction in a fixed lock hierarchy:

1. Validate positive integer `amount_cents`, distinct account identifiers, and matching ISO currency.
2. Compute canonical SHA256 `request_hash` over transfer fields.
3. Acquire `pg_advisory_xact_lock(hashtextextended(idempotency_key, 0))` to serialize concurrent retries sharing the same `Idempotency-Key` before any row locks are taken.
4. Check `ledger_transactions` for `idempotency_key`. Identical `request_hash` returns the existing transaction (`replayed=true`); differing `request_hash` raises `HTTP 409 Conflict`.
5. Lock both rows in `accounts` using `SELECT ... WHERE id IN (...) ORDER BY id ASC FOR UPDATE`. Global ascending UUID order eliminates circular wait across opposing transfers (`A -> B` vs `B -> A`).
6. Verify non negative balance for accounts with `allow_negative = false`.
7. Insert `ledger_transactions`, flush parent row, insert balanced `DEBIT` and `CREDIT` rows into `ledger_entries`, increment account balances and `version` columns, and insert an unpublished row into `outbox_events`.
8. Commit atomically.

## Dispute State Machine and Escrow Accounting

Dispute resolution enforces explicit legal state transitions, optimistic `version` checks, and 15 day merchant SLA deadlines. Every financial milestone posts a balanced double entry transfer through the dedicated `escrow:avalon_hold` account.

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

## AWS Cloud Mapping

The modular Terraform configuration in `infra/terraform/` provisions:

- `modules/frontend_cdn`: Private S3 bucket with public access block, CloudFront Origin Access Control (OAC), and `/api/*` pass through routing to the Application Load Balancer.
- `modules/backend_service`: Immutable ECR repository, ECS Fargate cluster running separate `api` and `worker` services in private subnets, Application Load Balancer with `/health` checks, and least privilege IAM task roles scoped to the SQS queue ARN.
- `modules/database`: Encrypted multi AZ RDS PostgreSQL 16 instance in private subnets with security group ingress restricted strictly to ECS tasks.
- `modules/messaging`: Amazon SQS event queue with server side encryption and a Dead Letter Queue redrive policy after 5 failed receives.
- `modules/observability`: CloudWatch log groups for API and worker containers plus metric alarms for SQS DLQ depth, RDS CPU, and ECS cluster CPU.
