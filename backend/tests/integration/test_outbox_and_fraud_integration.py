from __future__ import annotations

import uuid

import pytest
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, FraudAlert, OutboxEvent
from app.events.bus import RedisStreamsEventBus
from app.fraud.engine import FraudEngine, FraudRuleCode
from app.ledger.service import LedgerService
from app.ledger.types import TransactionType, TransferRequest
from app.outbox.relay import OutboxRelay


@pytest.mark.asyncio
async def test_outbox_skip_locked_relay_and_fraud_engine_end_to_end(
    db_session: AsyncSession, redis_client: Redis
) -> None:
    nadia = await db_session.scalar(
        select(Account).where(Account.code == "customer:nadia_patel")
    )
    coffee = await db_session.scalar(
        select(Account).where(Account.code == "merchant:quidi_vidi_coffee")
    )
    assert nadia is not None and coffee is not None

    ledger = LedgerService()
    amounts = [250, 250, 250, 300, 199, 450, 180, 220, 310, 490]
    for idx, amt in enumerate(amounts):
        await ledger.post_transfer(
            db_session,
            TransferRequest(
                idempotency_key=f"fraud-e2e-{uuid.uuid4().hex}-{idx}",
                source_account_id=nadia.id,
                destination_account_id=coffee.id,
                amount_cents=amt,
                currency="CAD",
                tx_type=TransactionType.TRANSFER,
                reference=f"Small test charge {idx}",
            ),
        )

    unpublished_before = (
        await db_session.scalars(
            select(OutboxEvent).where(OutboxEvent.published_at.is_(None))
        )
    ).all()
    assert len(unpublished_before) == len(amounts)

    stream = f"test:stream:{uuid.uuid4().hex[:8]}"
    group = "fraud-test-group"
    bus = RedisStreamsEventBus(redis_client)
    await bus.ensure_group(stream, group)

    relay = OutboxRelay(event_bus=bus, topic=stream)
    published_count = await relay.relay_batch(db_session, batch_size=50)
    assert published_count == len(amounts)

    unpublished_after = (
        await db_session.scalars(
            select(OutboxEvent).where(OutboxEvent.published_at.is_(None))
        )
    ).all()
    assert len(unpublished_after) == 0

    messages = await bus.consume(stream, group, "consumer-1", count=50, block_ms=100)
    assert len(messages) == len(amounts)

    engine = FraudEngine()
    for msg in messages:
        await engine.process_event(
            db_session,
            event_id=msg.event_id,
            event_type=msg.event_type,
            payload=msg.payload,
            realtime_redis=redis_client,
        )
        await bus.ack(stream, group, msg.message_id)

    alerts = (await db_session.scalars(select(FraudAlert))).all()
    rule_codes = {alert.rule_code for alert in alerts}
    assert str(FraudRuleCode.CARD_TESTING_BURST) in rule_codes
    assert str(FraudRuleCode.DUPLICATE_AMOUNT_STREAK) in rule_codes
    assert str(FraudRuleCode.HIGH_VELOCITY_SPIKE) in rule_codes
