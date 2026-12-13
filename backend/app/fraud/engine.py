from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import structlog
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, FraudAlert, LedgerTransaction, ProcessedEvent

logger = structlog.get_logger(__name__)

CARD_TESTING_MAX_CENTS = 500
CARD_TESTING_MIN_COUNT = 5
CARD_TESTING_WINDOW_SECONDS = 60

HIGH_VELOCITY_MIN_COUNT = 10
HIGH_VELOCITY_WINDOW_SECONDS = 60

DUPLICATE_AMOUNT_MIN_COUNT = 3
DUPLICATE_AMOUNT_WINDOW_SECONDS = 120


class FraudRuleCode(StrEnum):
    CARD_TESTING_BURST = "CARD_TESTING_BURST"
    HIGH_VELOCITY_SPIKE = "HIGH_VELOCITY_SPIKE"
    DUPLICATE_AMOUNT_STREAK = "DUPLICATE_AMOUNT_STREAK"


class FraudSeverity(StrEnum):
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class TransferSample:
    transaction_id: uuid.UUID
    source_account_id: uuid.UUID
    amount_cents: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class FraudSignal:
    rule_code: FraudRuleCode
    severity: FraudSeverity
    details: dict[str, Any]


def evaluate_fraud_rules(
    recent_transfers: list[TransferSample],
    current: TransferSample,
) -> list[FraudSignal]:
    """Evaluate deterministic sliding window fraud rules on outgoing transfers for one account."""
    signals: list[FraudSignal] = []

    same_account = [
        item
        for item in recent_transfers
        if item.source_account_id == current.source_account_id
        and item.created_at <= current.created_at
    ]
    if all(item.transaction_id != current.transaction_id for item in same_account):
        same_account.append(current)

    cutoff_60s = current.created_at - timedelta(seconds=HIGH_VELOCITY_WINDOW_SECONDS)
    within_60s = [item for item in same_account if item.created_at >= cutoff_60s]

    small_within_60s = [item for item in within_60s if item.amount_cents <= CARD_TESTING_MAX_CENTS]
    if (
        current.amount_cents <= CARD_TESTING_MAX_CENTS
        and len(small_within_60s) >= CARD_TESTING_MIN_COUNT
    ):
        signals.append(
            FraudSignal(
                rule_code=FraudRuleCode.CARD_TESTING_BURST,
                severity=FraudSeverity.HIGH,
                details={
                    "count_in_window": len(small_within_60s),
                    "window_seconds": CARD_TESTING_WINDOW_SECONDS,
                    "threshold_cents": CARD_TESTING_MAX_CENTS,
                    "trigger_amount_cents": current.amount_cents,
                    "summary": (
                        f"{len(small_within_60s)} small transfers at or below "
                        f"${CARD_TESTING_MAX_CENTS / 100:.2f} within {CARD_TESTING_WINDOW_SECONDS}s"
                    ),
                },
            )
        )

    if len(within_60s) >= HIGH_VELOCITY_MIN_COUNT:
        signals.append(
            FraudSignal(
                rule_code=FraudRuleCode.HIGH_VELOCITY_SPIKE,
                severity=FraudSeverity.CRITICAL,
                details={
                    "count_in_window": len(within_60s),
                    "window_seconds": HIGH_VELOCITY_WINDOW_SECONDS,
                    "trigger_amount_cents": current.amount_cents,
                    "summary": (
                        f"{len(within_60s)} outgoing transfers within "
                        f"{HIGH_VELOCITY_WINDOW_SECONDS}s velocity window"
                    ),
                },
            )
        )

    cutoff_120s = current.created_at - timedelta(seconds=DUPLICATE_AMOUNT_WINDOW_SECONDS)
    matching_amount = [
        item
        for item in same_account
        if item.created_at >= cutoff_120s and item.amount_cents == current.amount_cents
    ]
    if len(matching_amount) >= DUPLICATE_AMOUNT_MIN_COUNT:
        signals.append(
            FraudSignal(
                rule_code=FraudRuleCode.DUPLICATE_AMOUNT_STREAK,
                severity=FraudSeverity.MEDIUM,
                details={
                    "count_in_window": len(matching_amount),
                    "window_seconds": DUPLICATE_AMOUNT_WINDOW_SECONDS,
                    "repeated_amount_cents": current.amount_cents,
                    "summary": (
                        f"{len(matching_amount)} identical transfers of "
                        f"${current.amount_cents / 100:.2f} within "
                        f"{DUPLICATE_AMOUNT_WINDOW_SECONDS}s"
                    ),
                },
            )
        )

    return signals


class FraudEngine:
    def __init__(
        self,
        consumer_name: str = "fraud-engine",
        realtime_channel: str = "zerosheet:telemetry",
    ) -> None:
        self._consumer_name = consumer_name
        self._realtime_channel = realtime_channel

    async def process_event(
        self,
        session: AsyncSession,
        *,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
        realtime_redis: Redis | None = None,
    ) -> list[FraudAlert]:
        event_uuid = uuid.UUID(event_id)

        # Record event_id idempotently so broker redelivery after a crash is a no-op.
        # TODO: the unique key is event_id alone. Make it (event_id, consumer_name)
        # before a second consumer reads the same stream.
        insert_processed = (
            pg_insert(ProcessedEvent)
            .values(
                event_id=event_uuid,
                consumer_name=self._consumer_name,
                processed_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
            .returning(ProcessedEvent.event_id)
        )
        claimed = (await session.execute(insert_processed)).scalar_one_or_none()
        if claimed is None:
            await session.rollback()
            return []

        if event_type != "transfer.posted" or payload.get("tx_type") != "TRANSFER":
            await session.commit()
            return []

        tx_id = uuid.UUID(str(payload["transaction_id"]))
        source_account_id = uuid.UUID(str(payload["source_account_id"]))
        amount_cents = int(payload["amount_cents"])
        raw_created = str(payload.get("created_at", ""))
        created_at = datetime.fromisoformat(raw_created) if raw_created else datetime.now(UTC)

        window_start = created_at - timedelta(seconds=DUPLICATE_AMOUNT_WINDOW_SECONDS)
        recent_rows = (
            await session.scalars(
                select(LedgerTransaction).where(
                    LedgerTransaction.source_account_id == source_account_id,
                    LedgerTransaction.tx_type == "TRANSFER",
                    LedgerTransaction.created_at >= window_start,
                    LedgerTransaction.created_at <= created_at,
                )
            )
        ).all()

        samples = [
            TransferSample(
                transaction_id=row.id,
                source_account_id=row.source_account_id,
                amount_cents=row.amount_cents,
                created_at=row.created_at,
            )
            for row in recent_rows
        ]
        current = TransferSample(
            transaction_id=tx_id,
            source_account_id=source_account_id,
            amount_cents=amount_cents,
            created_at=created_at,
        )
        signals = evaluate_fraud_rules(samples, current)

        created_alerts: list[FraudAlert] = []
        now = datetime.now(UTC)
        account = await session.scalar(select(Account).where(Account.id == source_account_id))
        account_name = account.name if account is not None else str(source_account_id)

        for signal in signals:
            alert_id = uuid.uuid4()
            stmt = (
                pg_insert(FraudAlert)
                .values(
                    id=alert_id,
                    account_id=source_account_id,
                    transaction_id=tx_id,
                    rule_code=str(signal.rule_code),
                    severity=str(signal.severity),
                    details={**signal.details, "account_name": account_name},
                    created_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_fraud_alert_tx_rule")
                .returning(FraudAlert.id)
            )
            inserted_id = (await session.execute(stmt)).scalar_one_or_none()
            if inserted_id is not None:
                alert = await session.get(FraudAlert, inserted_id)
                if alert is not None:
                    created_alerts.append(alert)

        await session.commit()

        if created_alerts and realtime_redis is not None:
            for alert in created_alerts:
                message = json.dumps(
                    {
                        "type": "fraud_alert",
                        "data": {
                            "id": str(alert.id),
                            "account_id": str(alert.account_id),
                            "account_name": account_name,
                            "transaction_id": str(alert.transaction_id),
                            "rule_code": alert.rule_code,
                            "severity": alert.severity,
                            "details": alert.details,
                            "created_at": alert.created_at.isoformat(),
                        },
                    },
                    separators=(",", ":"),
                )
                await realtime_redis.publish(self._realtime_channel, message)

        if created_alerts:
            logger.info(
                "fraud_alerts_created",
                count=len(created_alerts),
                account_id=str(source_account_id),
                transaction_id=str(tx_id),
                rules=[alert.rule_code for alert in created_alerts],
            )
        return created_alerts
