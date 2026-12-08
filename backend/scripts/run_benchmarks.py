from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass

from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.chaos.runner import ChaosController
from app.db.models import Account, FraudAlert
from app.db.session import create_engine, create_session_factory
from app.events.bus import RedisStreamsEventBus
from app.fraud.engine import FraudEngine
from app.ledger.invariants import verify_ledger_invariants
from app.ledger.seed import seed_initial_ledger
from app.ledger.service import LedgerService
from app.ledger.types import TransactionType, TransferRequest
from app.outbox.relay import OutboxRelay
from app.telemetry.metrics import RealtimeHub, TelemetryRecorder, compute_percentile


@dataclass(frozen=True, slots=True)
class WorkloadResult:
    name: str
    total_requests: int
    concurrency: int
    unique_posted: int
    duplicate_blocks: int
    deadlocks: int
    duration_ms: float
    throughput_tps: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    drift_cents: int
    verified: bool


async def run_all_benchmarks() -> dict[str, object]:
    db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://ledgerpulse:ledgerpulse@postgres:5432/ledgerpulse",
    )
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")

    engine = create_engine(db_url)
    session_factory = create_session_factory(engine)
    redis_client = Redis.from_url(redis_url, decode_responses=True)

    async def reset_state() -> dict[str, Account]:
        await redis_client.flushdb()
        async with session_factory() as session:
            await session.execute(
                text(
                    """
                    TRUNCATE TABLE
                        fraud_alerts,
                        processed_events,
                        disputes,
                        outbox_events,
                        ledger_entries,
                        ledger_transactions,
                        accounts
                    RESTART IDENTITY CASCADE
                    """
                )
            )
            await session.commit()
            return await seed_initial_ledger(session)

    results: list[WorkloadResult] = []
    ledger = LedgerService()

    # Workload 1: 300 concurrent bidirectional transfers across opposing account pairs.
    accts = await reset_state()
    pairs = [
        (accts["customer:nadia_patel"].id, accts["merchant:quidi_vidi_coffee"].id),
        (accts["merchant:quidi_vidi_coffee"].id, accts["customer:nadia_patel"].id),
        (accts["customer:devon_macleod"].id, accts["merchant:cabot_marine"].id),
        (accts["merchant:cabot_marine"].id, accts["customer:devon_macleod"].id),
        (accts["customer:chloe_arsenault"].id, accts["customer:liam_oconnor"].id),
        (accts["customer:liam_oconnor"].id, accts["customer:chloe_arsenault"].id),
    ]
    latencies_w1: list[float] = []
    deadlocks_w1 = 0
    posted_w1 = 0
    sem_w1 = asyncio.Semaphore(32)
    t0_w1 = time.perf_counter()

    async def exec_w1(idx: int) -> None:
        nonlocal deadlocks_w1, posted_w1
        src, dst = pairs[idx % len(pairs)]
        req = TransferRequest(
            idempotency_key=f"bench:w1:{idx}:{uuid.uuid4().hex[:6]}",
            source_account_id=src,
            destination_account_id=dst,
            amount_cents=1_000 + (idx % 9) * 150,
            currency="CAD",
            tx_type=TransactionType.TRANSFER,
            reference=f"Bench W1 {idx}",
        )
        async with sem_w1:
            t_req = time.perf_counter()
            try:
                async with session_factory() as session:
                    res = await ledger.post_transfer(session, req)
                    if not res.replayed:
                        posted_w1 += 1
            except DBAPIError as exc:
                if "deadlock" in str(exc).lower():
                    deadlocks_w1 += 1
                raise
            latencies_w1.append((time.perf_counter() - t_req) * 1000.0)

    await asyncio.gather(*(exec_w1(i) for i in range(300)))
    dur_w1 = (time.perf_counter() - t0_w1) * 1000.0
    async with session_factory() as verify_s:
        inv_w1 = await verify_ledger_invariants(verify_s)

    results.append(
        WorkloadResult(
            name="Bidirectional Contention (300 tx, A <-> B)",
            total_requests=300,
            concurrency=32,
            unique_posted=posted_w1,
            duplicate_blocks=0,
            deadlocks=deadlocks_w1,
            duration_ms=round(dur_w1, 2),
            throughput_tps=round(300 / (dur_w1 / 1000.0), 1),
            p50_ms=compute_percentile(latencies_w1, 50.0),
            p95_ms=compute_percentile(latencies_w1, 95.0),
            p99_ms=compute_percentile(latencies_w1, 99.0),
            drift_cents=inv_w1.drift_cents,
            verified=inv_w1.verified,
        )
    )

    # Workload 2: 50 concurrent requests sharing one Idempotency-Key.
    accts = await reset_state()
    shared_req = TransferRequest(
        idempotency_key=f"bench:storm:{uuid.uuid4().hex}",
        source_account_id=accts["customer:nadia_patel"].id,
        destination_account_id=accts["merchant:quidi_vidi_coffee"].id,
        amount_cents=6_400,
        currency="CAD",
        tx_type=TransactionType.TRANSFER,
        reference="Idempotency storm benchmark",
    )
    latencies_w2: list[float] = []
    posted_w2 = 0
    replayed_w2 = 0
    t0_w2 = time.perf_counter()

    async def exec_w2() -> None:
        nonlocal posted_w2, replayed_w2
        t_req = time.perf_counter()
        async with session_factory() as session:
            res = await ledger.post_transfer(session, shared_req)
            if res.replayed:
                replayed_w2 += 1
            else:
                posted_w2 += 1
        latencies_w2.append((time.perf_counter() - t_req) * 1000.0)

    await asyncio.gather(*(exec_w2() for _ in range(50)))
    dur_w2 = (time.perf_counter() - t0_w2) * 1000.0
    async with session_factory() as verify_s:
        inv_w2 = await verify_ledger_invariants(verify_s, duplicate_blocks=replayed_w2)

    results.append(
        WorkloadResult(
            name="Idempotency Storm (50 identical key)",
            total_requests=50,
            concurrency=50,
            unique_posted=posted_w2,
            duplicate_blocks=replayed_w2,
            deadlocks=0,
            duration_ms=round(dur_w2, 2),
            throughput_tps=round(50 / (dur_w2 / 1000.0), 1),
            p50_ms=compute_percentile(latencies_w2, 50.0),
            p95_ms=compute_percentile(latencies_w2, 95.0),
            p99_ms=compute_percentile(latencies_w2, 99.0),
            drift_cents=inv_w2.drift_cents,
            verified=inv_w2.verified,
        )
    )

    # Workload 3: Chaos burst (200 transfers, 35% duplicate replays, card testing fraud burst).
    await reset_state()
    telemetry = TelemetryRecorder(redis_client=redis_client)
    hub = RealtimeHub()
    chaos = ChaosController(telemetry=telemetry, realtime_hub=hub)
    chaos.update_config(duplicate_rate=0.35, injected_latency_ms=0, enable_fraud_burst=True)
    burst = await chaos.run_burst(session_factory, total_transfers=200, concurrency=24)

    # Drain outbox through Redis Streams into FraudEngine and measure end-to-end fraud scoring.
    stream = f"bench:stream:{uuid.uuid4().hex[:8]}"
    bus = RedisStreamsEventBus(redis_client)
    await bus.ensure_group(stream, "bench-fraud")
    relay = OutboxRelay(event_bus=bus, topic=stream)
    fraud = FraudEngine()

    t_outbox = time.perf_counter()
    relayed_total = 0
    while True:
        async with session_factory() as rel_s:
            batch = await relay.relay_batch(rel_s, batch_size=100)
        relayed_total += batch
        if batch == 0:
            break

    consumed_total = 0
    while True:
        msgs = await bus.consume(stream, "bench-fraud", "bench-c1", count=100, block_ms=50)
        if not msgs:
            break
        for msg in msgs:
            async with session_factory() as cons_s:
                await fraud.process_event(
                    cons_s,
                    event_id=msg.event_id,
                    event_type=msg.event_type,
                    payload=msg.payload,
                    realtime_redis=redis_client,
                )
            await bus.ack(stream, "bench-fraud", msg.message_id)
            consumed_total += 1
    outbox_fraud_ms = round((time.perf_counter() - t_outbox) * 1000.0, 2)

    async with session_factory() as count_s:
        alert_count = int((await count_s.scalar(select(func.count(FraudAlert.id)))) or 0)

    results.append(
        WorkloadResult(
            name="Chaos Burst (200 tx, 35% dupes + fraud)",
            total_requests=burst.total_attempts,
            concurrency=24,
            unique_posted=burst.unique_posted,
            duplicate_blocks=burst.duplicate_blocks,
            deadlocks=burst.deadlocks,
            duration_ms=burst.duration_ms,
            throughput_tps=burst.throughput_tps,
            p50_ms=burst.p50_ms,
            p95_ms=burst.p95_ms,
            p99_ms=burst.p99_ms,
            drift_cents=burst.drift_cents,
            verified=burst.invariants_verified,
        )
    )

    await reset_state()
    await redis_client.aclose()
    await engine.dispose()

    return {
        "workloads": [asdict(r) for r in results],
        "outbox_and_fraud_drain": {
            "events_relayed": relayed_total,
            "events_scored": consumed_total,
            "fraud_alerts_created": alert_count,
            "drain_duration_ms": outbox_fraud_ms,
        },
    }


def main() -> None:
    report = asyncio.run(run_all_benchmarks())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
