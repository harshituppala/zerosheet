from __future__ import annotations

import asyncio
import contextlib
import signal

import structlog
from redis.asyncio import Redis

from app.config import get_settings
from app.db.session import get_engine, get_session_factory
from app.disputes.service import DisputeService
from app.events.bus import build_event_bus
from app.fraud.engine import FraudEngine
from app.logging_config import configure_logging
from app.outbox.relay import OutboxRelay

logger = structlog.get_logger(__name__)

FRAUD_CONSUMER_GROUP = "fraud-engine"
FRAUD_CONSUMER_NAME = "worker-1"


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    event_bus = build_event_bus(settings, redis_client=redis_client)
    await event_bus.ensure_group(settings.event_stream_name, FRAUD_CONSUMER_GROUP)

    session_factory = get_session_factory()
    outbox_relay = OutboxRelay(event_bus=event_bus, topic=settings.event_stream_name)
    fraud_engine = FraudEngine(realtime_channel=settings.realtime_pubsub_channel)
    dispute_service = DisputeService()

    stop_event = asyncio.Event()

    def _request_stop() -> None:
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _request_stop)

    async def outbox_loop() -> None:
        while not stop_event.is_set():
            try:
                async with session_factory() as session:
                    published = await outbox_relay.relay_batch(session, batch_size=100)
                if published == 0:
                    await asyncio.sleep(settings.outbox_poll_interval_seconds)
            except Exception as exc:
                logger.error("outbox_loop_error", error=str(exc))
                await asyncio.sleep(1.0)

    async def fraud_loop() -> None:
        while not stop_event.is_set():
            try:
                messages = await event_bus.consume(
                    topic=settings.event_stream_name,
                    group=FRAUD_CONSUMER_GROUP,
                    consumer=FRAUD_CONSUMER_NAME,
                    count=50,
                    block_ms=settings.fraud_poll_block_ms,
                )
                for msg in messages:
                    async with session_factory() as session:
                        await fraud_engine.process_event(
                            session,
                            event_id=msg.event_id,
                            event_type=msg.event_type,
                            payload=msg.payload,
                            realtime_redis=redis_client,
                        )
                    await event_bus.ack(
                        topic=settings.event_stream_name,
                        group=FRAUD_CONSUMER_GROUP,
                        message_id=msg.message_id,
                    )
            except Exception as exc:
                if "NOGROUP" in str(exc):
                    logger.warning("fraud_group_missing_recreating", group=FRAUD_CONSUMER_GROUP)
                    with contextlib.suppress(Exception):
                        await event_bus.ensure_group(
                            settings.event_stream_name, FRAUD_CONSUMER_GROUP
                        )
                else:
                    logger.error("fraud_loop_error", error=str(exc))
                await asyncio.sleep(1.0)

    async def sla_loop() -> None:
        while not stop_event.is_set():
            try:
                async with session_factory() as session:
                    await dispute_service.expire_overdue_disputes(session)
            except Exception as exc:
                logger.error("sla_loop_error", error=str(exc))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    stop_event.wait(), timeout=settings.sla_check_interval_seconds
                )

    logger.info("worker_started", event_bus=settings.event_bus_backend)
    tasks = [
        asyncio.create_task(outbox_loop(), name="outbox_loop"),
        asyncio.create_task(fraud_loop(), name="fraud_loop"),
        asyncio.create_task(sla_loop(), name="sla_loop"),
    ]
    await stop_event.wait()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await redis_client.aclose()
    await get_engine().dispose()
    logger.info("worker_stopped")


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
