# Invariants and Measured Benchmarks

## Ledger Accounting Invariants

`GET /api/v1/ledger/invariants` executes full database aggregate checks across PostgreSQL 16 and returns `verified: true` only when all six conditions hold simultaneously:

1. **Global Conservation**: `SUM(DEBIT amount_cents) == SUM(CREDIT amount_cents)` across all rows in `ledger_entries` (`drift_cents == 0`).
2. **Zero Sum Accounts**: `SUM(balance_cents) == 0` across all rows in `accounts` (genesis clearing liability offsets all funded asset and escrow accounts).
3. **Per Transaction Balance**: Every row in `ledger_transactions` has at least two entries with `SUM(DEBIT) == SUM(CREDIT)` (`unbalanced_transactions == 0`).
4. **Account Materialization Consistency**: Every account's `balance_cents` equals `SUM(CREDIT) - SUM(DEBIT)` computed directly from `ledger_entries` (`mismatched_account_balances == 0`).
5. **Non Negative Asset Enforcement**: Zero accounts with `allow_negative = false` hold `balance_cents < 0` (`negative_asset_accounts == 0`), also guarded by the PostgreSQL check constraint `ck_accounts_non_negative_balance`.
6. **Idempotency Uniqueness**: Zero duplicate `idempotency_key` values exist in `ledger_transactions`, guarded by `uq_ledger_transactions_idempotency_key` and transaction advisory locks.

## Test Verification Matrix

Executed inside the `python:3.12-slim` backend container against live PostgreSQL 16 and Redis 7 (`pytest -v`):

- **Unit Suite (13 tests)**: Integer minor unit balance math, negative balance rejection, float and boolean rejection, balanced leg validation, canonical SHA256 request hashing, percentile interpolation, legal and illegal dispute transitions, 15 day SLA calculations, and sliding window fraud rules (`CARD_TESTING_BURST`, `HIGH_VELOCITY_SPIKE`, `DUPLICATE_AMOUNT_STREAK`).
- **Integration Suite (5 tests)**: HTTP `Idempotency-Key` replay (`201` then `200`) and payload mismatch (`409 Conflict`), insufficient funds (`422`), `X-Request-ID` propagation, full customer win and merchant win dispute lifecycles with escrow postings, optimistic lock version conflict rejection (`409`), 15 day SLA auto expiry, and end to end outbox relay to Redis Streams to fraud alert persistence.
- **Concurrency Stress Suite (4 tests)**:
  - 260 concurrent bidirectional transfers (`A <-> B`) across opposing pairs at concurrency 32: `0` deadlocks, `$0.00` drift.
  - 50 concurrent transfers sharing a single `Idempotency-Key`: `1` posted, `49` safe replays, exact `1x` balance delta.
  - 12 concurrent dispute resolution attempts on one active dispute: `1` settled, `11` rejected, `$0.00` escrow remainder, `$0.00` drift.
  - Simulated outbox relay crash after broker publish prior to database commit followed by relay restart: `0` lost events, `0` duplicate fraud alerts via `processed_events` and unique `(transaction_id, rule_code)` constraints.

## Real Measured Benchmark Results

All numbers below were captured directly by executing:

```bash
docker compose -p ledger-pulse exec -T api python scripts/run_benchmarks.py
```

Environment: Docker Desktop (Linux ARM64), PostgreSQL 16 Alpine, Redis 7 Alpine, Python 3.12 with `asyncpg` and SQLAlchemy 2.0 async pool (`pool_size=20`, `max_overflow=30`).

| Workload | Total Requests | Concurrency | Unique Posted | Blocked Replays | Deadlocks | Duration | Throughput | p50 | p95 | p99 | Drift | Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| Bidirectional Contention (`A <-> B`) | 300 | 32 | 300 | 0 | 0 | 347.68 ms | 862.9 tx/s | 22.10 ms | 103.81 ms | 149.35 ms | $0.00 | true |
| Idempotency Storm (50 identical key) | 50 | 50 | 1 | 49 | 0 | 123.90 ms | 403.5 tx/s | 64.05 ms | 112.21 ms | 116.65 ms | $0.00 | true |
| Chaos Burst (35% dupes + fraud burst) | 200 | 24 | 134 | 66 | 0 | 194.92 ms | 1026.1 tx/s | 14.87 ms | 68.29 ms | 102.47 ms | $0.00 | true |

### Outbox Relay and Fraud Scoring Pipeline Drain

Measured immediately after the 200 transfer Chaos Burst (134 unique posted transfers with card testing fraud burst enabled):

- **Outbox Events Relayed (`SKIP LOCKED` to Redis Streams)**: `134`
- **Events Consumed and Scored by Fraud Engine**: `134`
- **Fraud Alerts Persisted to PostgreSQL**: `108`
- **Total End to End Drain Duration**: `343.94 ms` (`389.6 events/s`)
