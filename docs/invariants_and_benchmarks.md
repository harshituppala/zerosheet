# Invariants and Measured Benchmarks

## What ZeroSheet checks to prove `$0.00` drift

Calling `GET /api/v1/ledger/invariants` runs live aggregate queries directly against PostgreSQL 16 and returns `verified: true` only when all six checks pass at once:

1. **Global conservation**: `SUM(DEBIT amount_cents) == SUM(CREDIT amount_cents)` across all rows in `ledger_entries` (`drift_cents == 0`).
2. **Zero sum accounts**: `SUM(balance_cents) == 0` across all rows in `accounts`, because the clearing liability offsets every dollar sitting in customer, merchant, and escrow accounts.
3. **Balanced transactions**: Every row in `ledger_transactions` has at least two entries whose debits equal its credits (`unbalanced_transactions == 0`).
4. **Stored balance matches journal history**: Each account's `balance_cents` equals `SUM(CREDIT) - SUM(DEBIT)` computed straight from `ledger_entries` (`mismatched_account_balances == 0`).
5. **No negative asset balances**: Zero accounts with `allow_negative = false` drop below zero (`negative_asset_accounts == 0`), enforced in both application code and the PostgreSQL `ck_accounts_non_negative_balance` constraint.
6. **Unique idempotency keys**: Zero duplicate `idempotency_key` rows exist in `ledger_transactions`, enforced by `uq_ledger_transactions_idempotency_key` and transaction advisory locks.

## Test coverage

All 22 tests run inside the `python:3.12-slim` backend container against live PostgreSQL 16 and Redis 7 (`pytest -v`):

- **Unit tests (13)**: Integer cent balance arithmetic, negative balance rejection, float and boolean input rejection, balanced leg checks, canonical SHA256 hashing, percentile math, valid and invalid dispute transitions, 15 day SLA deadlines, and all three sliding window fraud rules (`CARD_TESTING_BURST`, `HIGH_VELOCITY_SPIKE`, `DUPLICATE_AMOUNT_STREAK`).
- **Integration tests (5)**: HTTP `Idempotency-Key` replay (`201` then `200`) and payload conflict (`409`), insufficient funds rejection (`422`), `X-Request-ID` header echo, full customer win and merchant win dispute flows with escrow accounting, optimistic version conflict (`409`), 15 day SLA auto expiry, and end to end outbox relay into Redis Streams and fraud alert storage.
- **Concurrency stress tests (4)**:
  - 260 concurrent opposing transfers (`A <-> B`) at concurrency 32: `0` deadlocks, `$0.00` drift.
  - 50 concurrent requests with the same `Idempotency-Key`: `1` posted, `49` safe replays, exact `1x` balance change.
  - 12 concurrent resolution calls on one open dispute: `1` settled, `11` rejected, `$0.00` left in escrow, `$0.00` drift.
  - Simulated worker crash after publishing to Redis Streams but before committing `published_at`, followed by relay restart: `0` lost events and `0` duplicate fraud alerts thanks to `processed_events` and unique `(transaction_id, rule_code)` keys.

## Benchmark results

Recorded by running:

```bash
docker compose -p zerosheet exec -T api python scripts/run_benchmarks.py
```

Machine setup: Docker Desktop (Linux ARM64), PostgreSQL 16 Alpine, Redis 7 Alpine, Python 3.12 with `asyncpg` and SQLAlchemy 2.0 async pool (`pool_size=20`, `max_overflow=30`).

| Workload | Total Requests | Concurrency | Unique Posted | Blocked Replays | Deadlocks | Duration | Throughput | p50 | p95 | p99 | Drift | Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| Bidirectional contention (`A <-> B`) | 300 | 32 | 300 | 0 | 0 | 347.68 ms | 862.9 tx/s | 22.10 ms | 103.81 ms | 149.35 ms | $0.00 | true |
| Idempotency storm (50 identical key) | 50 | 50 | 1 | 49 | 0 | 123.90 ms | 403.5 tx/s | 64.05 ms | 112.21 ms | 116.65 ms | $0.00 | true |
| Stress burst (35% dupes + fraud) | 200 | 24 | 134 | 66 | 0 | 194.92 ms | 1026.1 tx/s | 14.87 ms | 68.29 ms | 102.47 ms | $0.00 | true |

### Outbox relay and fraud scoring drain

Measured right after the 200 transfer stress burst (134 unique posted transfers with suspicious spending enabled):

- **Outbox events relayed (`SKIP LOCKED` to Redis Streams)**: `134`
- **Events consumed and scored by the fraud engine**: `134`
- **Fraud alerts written to PostgreSQL**: `108`
- **Total drain time**: `343.94 ms` (`389.6 events/s`)
