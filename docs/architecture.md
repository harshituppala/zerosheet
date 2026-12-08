# ZeroSheet Architecture

## How the pieces fit together

ZeroSheet keeps money writes synchronous and strict, while pushing fraud scoring and live UI updates onto an asynchronous path via a transactional outbox. Locally, the worker uses Redis Streams and Redis Pub/Sub. On AWS, setting `EVENT_BUS_BACKEND=sqs` swaps the stream adapter to Amazon SQS without changing the ledger or fraud code.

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

## How a single transfer commits

Every transfer runs inside one PostgreSQL transaction using the same lock order so concurrent requests cannot race or deadlock:

1. Validate that `amount_cents` is a positive integer, source and destination accounts differ, and currencies match.
2. Hash the canonical transfer payload with SHA256.
3. Take `pg_advisory_xact_lock(hashtextextended(idempotency_key, 0))` so duplicate retries using the same `Idempotency-Key` wait in line before touching account rows.
4. Look up `idempotency_key` in `ledger_transactions`. If the key already exists with the same hash, return the original transaction (`replayed=true`). If the hash differs, return `HTTP 409 Conflict`.
5. Lock both account rows in ascending UUID order (`SELECT ... WHERE id IN (...) ORDER BY id ASC FOR UPDATE`). Locking in a global order prevents opposing transfers (`A -> B` and `B -> A`) from ever deadlocking.
6. Check that any account with `allow_negative = false` has enough funds to cover the debit.
7. Insert the row into `ledger_transactions`, write matching `DEBIT` and `CREDIT` rows into `ledger_entries`, update both account balances and `version` numbers, and append an unpublished event to `outbox_events`.
8. Commit everything together. If the transaction rolls back, neither the balance change nor the outbox event exists.

## Dispute lifecycle and escrow accounting

Disputes follow a strict state machine guarded by optimistic `version` checks and a 15 day merchant SLA window. Every time money changes hands during a dispute, ZeroSheet writes a balanced double entry transfer through the dedicated `escrow:avalon_hold` account.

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

## AWS infrastructure layout

The Terraform setup under `infra/terraform/` is split into five modules so each layer can be reviewed and maintained cleanly:

- `modules/frontend_cdn`: Private S3 bucket with public access blocked, CloudFront Origin Access Control (OAC), and `/api/*` forwarding to the backend load balancer.
- `modules/backend_service`: Immutable ECR repo, ECS Fargate cluster running separate `api` and `worker` services in private subnets, an Application Load Balancer checking `/health`, and least privilege IAM roles scoped to the SQS queue ARN.
- `modules/database`: Encrypted multi AZ RDS PostgreSQL 16 instance in private subnets that only accepts connections from ECS task security groups.
- `modules/messaging`: Encrypted Amazon SQS queue paired with a Dead Letter Queue after 5 failed receives.
- `modules/observability`: CloudWatch log groups for API and worker tasks, plus alarms for SQS dead letter depth, RDS CPU, and ECS CPU.
