# Invariants and Measured Benchmarks

## Six checks that prove `$0.00` drift

Unit tests catch logic bugs before deploy, but a payment ledger also needs a live audit query you can run at any moment against real database state. Calling `GET /api/v1/ledger/invariants` executes aggregate SQL directly against PostgreSQL 16 and returns `verified: true` only when all six checks pass simultaneously:

1. **Global debit-credit conservation**: `SUM(DEBIT amount_cents) == SUM(CREDIT amount_cents)` across all rows in `ledger_entries` (`drift_cents == 0`). If a single leg were ever written without its mirror, this catches it immediately.
2. **Zero-sum account balances**: `SUM(balance_cents) == 0` across every row in `accounts`. Because initial funding originates from the clearing liability account, every positive dollar sitting in customer, merchant, and escrow accounts is offset by an equal negative balance in clearing.
3. **Every transaction is self-balanced**: Every row in `ledger_transactions` has at least two rows in `ledger_entries` whose debits equal its credits (`unbalanced_transactions == 0`).
4. **Stored balances match journal history**: Each account's materialized `balance_cents` matches `SUM(CREDIT) - SUM(DEBIT)` recomputed directly from `ledger_entries` (`mismatched_account_balances == 0`). That guarantees the cached balance column has never drifted from the append-only journal.
5. **No negative asset accounts**: Zero accounts with `allow_negative = false` hold a balance below zero (`negative_asset_accounts == 0`), enforced both in application checks and by the PostgreSQL `ck_accounts_non_negative_balance` constraint.
6. **Unique idempotency keys**: Zero duplicate `idempotency_key` values exist in `ledger_transactions`, backed by `uq_ledger_transactions_idempotency_key` and transaction-scoped advisory locks.

## Test suite breakdown

All 22 tests run inside the `python:3.12-slim` backend container against live PostgreSQL 16 and Redis 7 (`pytest -v`):

- **Unit tests (13)**: Integer-cent balance math, negative balance rejection, float and boolean rejection, balanced leg validation, canonical SHA256 request hashing, percentile calculation, allowed and disallowed dispute transitions, 15-day SLA deadlines, and all three sliding-window fraud rules (`CARD_TESTING_BURST`, `HIGH_VELOCITY_SPIKE`, `DUPLICATE_AMOUNT_STREAK`).
- **Integration tests (5)**: End-to-end HTTP `Idempotency-Key` replay (`201` then `200`) and payload mismatch (`409`), insufficient funds rejection (`422`), `X-Request-ID` header propagation, full customer-win and merchant-win dispute flows with linked escrow postings, optimistic version conflict (`409`), 15-day SLA auto-expiry, and outbox relay delivery through Redis Streams into `fraud_alerts`.
- **Concurrency stress tests (4)**:
  - **Opposing transfer contention**: 260 concurrent bidirectional transfers (`A <-> B`) at concurrency 32 finish with `0` deadlocks and `$0.00` drift.
  - **Idempotency race**: 50 concurrent requests carrying the exact same `Idempotency-Key` produce `1` posted transfer, `49` safe replays, and an exact `1x` balance change.
  - **Concurrent dispute settlement**: 12 simultaneous resolution calls against one open dispute result in `1` settlement, `11` rejections, `$0.00` remaining in escrow for the case, and `$0.00` drift.
  - **Worker crash recovery**: Simulates a worker crash after publishing to Redis Streams but before committing `outbox_events.published_at`, then restarts the relay. Result: `0` lost events and `0` duplicate fraud alerts because `processed_events` and unique `(transaction_id, rule_code)` constraints absorb the redelivery.

## Benchmark results

Recorded by running:

```bash
docker compose -p zerosheet exec -T api python scripts/run_benchmarks.py
```

Environment: Docker Desktop (Linux ARM64), PostgreSQL 16 Alpine, Redis 7 Alpine, Python 3.12 with `asyncpg` and SQLAlchemy 2.0 async pool (`pool_size=20`, `max_overflow=30`).

| Workload | Total Requests | Concurrency | Unique Posted | Blocked Replays | Deadlocks | Duration | Throughput | p50 | p95 | p99 | Drift | Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| Bidirectional contention (`A <-> B`) | 300 | 32 | 300 | 0 | 0 | 347.68 ms | 862.9 tx/s | 22.10 ms | 103.81 ms | 149.35 ms | $0.00 | true |
| Idempotency storm (50 identical key) | 50 | 50 | 1 | 49 | 0 | 123.90 ms | 403.5 tx/s | 64.05 ms | 112.21 ms | 116.65 ms | $0.00 | true |
| Stress burst (35% dupes + fraud) | 200 | 24 | 134 | 66 | 0 | 194.92 ms | 1026.1 tx/s | 14.87 ms | 68.29 ms | 102.47 ms | $0.00 | true |

### Reading the numbers

- **Why the 50-way idempotency storm has higher p50 (`64.05 ms`) than the mixed stress burst (`14.87 ms`)**: That is the advisory lock doing its job. All 50 requests share one `Idempotency-Key`, so 49 intentionally queue behind the first request's commit before returning their cached replay. When traffic spreads across normal accounts and keys (the 200-request stress burst), p50 drops to `14.87 ms` and throughput climbs to `1026.1 tx/s`.
- **Why bidirectional contention hits `0` deadlocks**: Even with 32 workers hammering the exact same two accounts in opposite directions, ascending UUID row locking guarantees every transaction acquires locks in the same order, trading deadlock aborts for short, bounded lock waits.

### Outbox relay and fraud scoring drain

Measured immediately after the 200-transfer stress burst (134 unique posted transfers with suspicious spending enabled):

- **Outbox events relayed (`SKIP LOCKED` to Redis Streams)**: `134`
- **Events consumed and scored by the fraud engine**: `134`
- **Fraud alerts written to PostgreSQL**: `108`
- **Total drain time**: `343.94 ms` (`389.6 events/s`)
