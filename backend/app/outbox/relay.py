from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OutboxEvent
from app.events.bus import EventBus

logger = structlog.get_logger(__name__)


class OutboxRelay:
    def __init__(self, event_bus: EventBus, topic: str = "zerosheet:ledger_events") -> None:
        self._bus = event_bus
        self._topic = topic

    async def relay_batch(self, session: AsyncSession, batch_size: int = 100) -> int:
        """Publish unpublished outbox rows using SKIP LOCKED so multiple relays stay safe."""
        pending = (
            await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.created_at.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).all()

        if not pending:
            return 0

        published_count = 0
        for event in pending:
            event.attempts += 1
            try:
                await self._bus.publish(
                    topic=self._topic,
                    event_id=str(event.id),
                    event_type=event.event_type,
                    payload=event.payload,
                )
                event.published_at = datetime.now(UTC)
                event.last_error = None
                published_count += 1
            except Exception as exc:
                # TODO: no backoff or attempt limit, so a broken event is retried on
                # every poll. SQS has a DLQ on AWS; locally nothing catches it.
                event.last_error = str(exc)[:500]
                logger.warning(
                    "outbox_publish_failed",
                    event_id=str(event.id),
                    event_type=event.event_type,
                    attempts=event.attempts,
                    error=str(exc),
                )

        await session.commit()
        if published_count > 0:
            logger.info("outbox_batch_published", count=published_count)
        return published_count
