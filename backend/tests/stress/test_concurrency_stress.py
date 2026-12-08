from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, FraudAlert, LedgerTransaction, OutboxEvent
from app.disputes.machine import DisputeOutcome, InvalidDisputeTransitionError
from app.disputes.service import DisputeService
from app.events.bus import BusMessage, EventBus, RedisStreamsEventBus
from app.fraud.engine import FraudEngine
from app.ledger.invariants import verify_ledger_invariants
from app.ledger.seed import ESCROW_ACCOUNT_CODE
from app.ledger.service import LedgerService
from app.ledger.types import TransactionType, TransferRequest
from app.outbox.relay import OutboxRelay


class FlakyEventBus(EventBus):
    """Wraps a real EventBus and simulates a crash after N publishes."""

    def __init__(self, inner: EventBus, fail_after: int) -> None:
        self._inner = inner
        self._fail_after = fail_after
        self.publish_attempts = 0
        self.published_event_ids: list[str] = []

    async def publish(
        self,
        topic: str,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        self.publish_attempts += 1
        msg_id = await self._inner.publish(topic, event_id, event_type, payload)
        self.published_event_ids.append(event_id)
        if self.publish_attempts == self._fail_after:
            # Simulate a broker-acknowledged publish followed by relay crash before DB commit.
            raise RuntimeError("simulated relay crash after publish")
        return msg_id

    async def ensure_group(self, topic: str, group: str) -> None:
        await self._inner.ensure_group(topic, group)

    async def consume(
        self,
        topic: str,
        group: str,
        consumer: str,
        *,
        count: int = 50,
        block_ms: int = 400,
    ) -> list[BusMessage]:
        return await self._inner.consume(topic, group, consumer, count=count, block_ms=block_ms)

    async def ack(self, topic: str, group: str, message_id: str) -> None:
        await self._inner.ack(topic, group, message_id)


@pytest.mark.asyncio
async def test_260_concurrent_bidirectional_transfers_zero_deadlocks_zero_drift(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as setup_session:
        nadia = await setup_session.scalar(
            select(Account).where(Account.code == "customer:nadia_patel")
        )
        devon = await setup_session.scalar(
            select(Account).where(Account.code == "customer:devon_macleod")
        )
        coffee = await setup_session.scalar(
            select(Account).where(Account.code == "merchant:quidi_vidi_coffee")
        )
        marine = await setup_session.scalar(
            select(Account).where(Account.code == "merchant:cabot_marine")
        )
        assert nadia and devon and coffee and marine

    pairs = [
        (nadia.id, coffee.id),
        (coffee.id, nadia.id),
        (devon.id, marine.id),
        (marine.id, devon.id),
        (nadia.id, devon.id),
        (devon.id, nadia.id),
    ]

    total_transfers = 260
    semaphore = asyncio.Semaphore(32)
    ledger = LedgerService()
    deadlocks = 0
    errors: list[str] = []

    async def run_one(idx: int) -> None:
        nonlocal deadlocks
        src, dst = pairs[idx % len(pairs)]
        req = TransferRequest(
            idempotency_key=f"stress-bidir-{idx}-{uuid.uuid4().hex[:8]}",
            source_account_id=src,
            destination_account_id=dst,
            amount_cents=500 + (idx % 7) * 100,
            currency="CAD",
            tx_type=TransactionType.TRANSFER,
            reference=f"Bidirectional stress {idx}",
        )
        async with semaphore:
            try:
                async with session_factory() as session:
                    result = await ledger.post_transfer(session, req)
                    assert result.replayed is False
            except DBAPIError as exc:
                if "deadlock" in str(exc).lower():
                    deadlocks += 1
                errors.append(str(exc))
            except Exception as exc:
                errors.append(str(exc))

    await asyncio.gather(*(run_one(i) for i in range(total_transfers)))

    assert deadlocks == 0
    assert errors == []

    async with session_factory() as verify_session:
        report = await verify_ledger_invariants(verify_session)
        assert report.verified is True
        assert report.drift_cents == 0
        assert report.sum_account_balances_cents == 0
        assert report.unbalanced_transactions == 0
        assert report.mismatched_account_balances == 0
        assert report.negative_asset_accounts == 0


@pytest.mark.asyncio
async def test_50_concurrent_requests_same_idempotency_key_post_exactly_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as setup_session:
        chloe = await setup_session.scalar(
            select(Account).where(Account.code == "customer:chloe_arsenault")
        )
        coffee = await setup_session.scalar(
            select(Account).where(Account.code == "merchant:quidi_vidi_coffee")
        )
        assert chloe and coffee
        chloe_start = chloe.balance_cents
        coffee_start = coffee.balance_cents

    shared_key = f"storm-key-{uuid.uuid4().hex}"
    req = TransferRequest(
        idempotency_key=shared_key,
        source_account_id=chloe.id,
        destination_account_id=coffee.id,
        amount_cents=7_500,
        currency="CAD",
        tx_type=TransactionType.TRANSFER,
        reference="Concurrent webhook storm",
    )
    ledger = LedgerService()

    async def send_attempt() -> tuple[uuid.UUID, bool]:
        async with session_factory() as session:
            result = await ledger.post_transfer(session, req)
            return result.transaction_id, result.replayed

    outcomes = await asyncio.gather(*(send_attempt() for _ in range(50)))
    tx_ids = {tx_id for tx_id, _ in outcomes}
    posted_count = sum(1 for _, replayed in outcomes if not replayed)
    replayed_count = sum(1 for _, replayed in outcomes if replayed)

    assert len(tx_ids) == 1
    assert posted_count == 1
    assert replayed_count == 49

    async with session_factory() as verify_session:
        chloe_end = await verify_session.get(Account, chloe.id)
        coffee_end = await verify_session.get(Account, coffee.id)
        assert chloe_end is not None and coffee_end is not None
        assert chloe_end.balance_cents == chloe_start - 7_500
        assert coffee_end.balance_cents == coffee_start + 7_500

        report = await verify_ledger_invariants(verify_session)
        assert report.verified is True
        assert report.drift_cents == 0


@pytest.mark.asyncio
async def test_concurrent_dispute_resolutions_settle_exactly_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = DisputeService()
    async with session_factory() as setup_session:
        orig_tx = await setup_session.scalar(
            select(LedgerTransaction).where(
                LedgerTransaction.idempotency_key == "seed:purchase:004"
            )
        )
        assert orig_tx is not None
        dispute = await service.open_dispute(
            setup_session,
            original_transaction_id=orig_tx.id,
            reason="Concurrent resolution race test",
        )

    async def attempt_resolve(idx: int) -> str:
        outcome = (
            DisputeOutcome.CUSTOMER_WIN if idx % 2 == 0 else DisputeOutcome.MERCHANT_WIN
        )
        try:
            async with session_factory() as session:
                await service.resolve_dispute(session, dispute.id, outcome=outcome)
                return "resolved"
        except InvalidDisputeTransitionError:
            return "rejected"

    results = await asyncio.gather(*(attempt_resolve(i) for i in range(12)))
    assert results.count("resolved") == 1
    assert results.count("rejected") == 11

    async with session_factory() as verify_session:
        escrow = await verify_session.scalar(
            select(Account).where(Account.code == ESCROW_ACCOUNT_CODE)
        )
        assert escrow is not None
        assert escrow.balance_cents == 0

        report = await verify_ledger_invariants(verify_session)
        assert report.verified is True
        assert report.drift_cents == 0


@pytest.mark.asyncio
async def test_outbox_crash_and_restart_zero_lost_events_idempotent_consumer(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: Redis,
) -> None:
    async with session_factory() as setup_session:
        liam = await setup_session.scalar(
            select(Account).where(Account.code == "customer:liam_oconnor")
        )
        coffee = await setup_session.scalar(
            select(Account).where(Account.code == "merchant:quidi_vidi_coffee")
        )
        assert liam and coffee

        ledger = LedgerService()
        for idx in range(6):
            await ledger.post_transfer(
                setup_session,
                TransferRequest(
                    idempotency_key=f"outbox-crash-{uuid.uuid4().hex}-{idx}",
                    source_account_id=liam.id,
                    destination_account_id=coffee.id,
                    amount_cents=250,
                    currency="CAD",
                    tx_type=TransactionType.TRANSFER,
                    reference=f"Crash recovery probe {idx}",
                ),
            )

    stream = f"test:crash:{uuid.uuid4().hex[:8]}"
    group = "fraud-crash-group"
    real_bus = RedisStreamsEventBus(redis_client)
    await real_bus.ensure_group(stream, group)

    # First relay fails on event #3 after publishing to Redis, leaving it unpublished in DB.
    flaky_bus = FlakyEventBus(real_bus, fail_after=3)
    flaky_relay = OutboxRelay(event_bus=flaky_bus, topic=stream)
    async with session_factory() as session1:
        published_first = await flaky_relay.relay_batch(session1, batch_size=20)
    assert published_first == 5

    # Restarted relay publishes the remaining unpublished event (causing a duplicate on the stream).
    clean_relay = OutboxRelay(event_bus=real_bus, topic=stream)
    async with session_factory() as session2:
        published_second = await clean_relay.relay_batch(session2, batch_size=20)
    assert published_second == 1

    # Verify zero unpublished rows remain in PostgreSQL.
    async with session_factory() as check_session:
        remaining = await check_session.scalar(
            select(func.count(OutboxEvent.id)).where(OutboxEvent.published_at.is_(None))
        )
        assert remaining == 0

    # Stream has 7 messages (6 unique + 1 duplicate from crash before DB commit).
    messages = await real_bus.consume(stream, group, "worker-recovery", count=50, block_ms=100)
    assert len(messages) == 7

    engine = FraudEngine()
    for msg in messages:
        async with session_factory() as consumer_session:
            await engine.process_event(
                consumer_session,
                event_id=msg.event_id,
                event_type=msg.event_type,
                payload=msg.payload,
                realtime_redis=redis_client,
            )
        await real_bus.ack(stream, group, msg.message_id)

    # Consumer idempotency guarantees no duplicate fraud alerts per (transaction_id, rule_code).
    async with session_factory() as verify_session:
        alerts = (await verify_session.scalars(select(FraudAlert))).all()
        assert len(alerts) >= 2
        keys = [(a.transaction_id, a.rule_code) for a in alerts]
        assert len(keys) == len(set(keys))
