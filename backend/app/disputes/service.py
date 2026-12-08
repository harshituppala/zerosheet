from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, Dispute, LedgerEntry, LedgerTransaction, OutboxEvent
from app.disputes.machine import (
    DEFAULT_SLA_DAYS,
    SLA_EXPIRABLE_STATUSES,
    DisputeError,
    DisputeNotFoundError,
    DisputeOutcome,
    DisputeStatus,
    DuplicateDisputeError,
    OptimisticLockError,
    compute_sla_deadline,
    outcome_to_status,
    validate_transition,
)
from app.ledger.seed import ESCROW_ACCOUNT_CODE
from app.ledger.service import LedgerService
from app.ledger.types import EntryDirection, TransactionType, TransferRequest

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LinkedLedgerEntry:
    id: uuid.UUID
    transaction_id: uuid.UUID
    tx_type: str
    account_id: uuid.UUID
    account_name: str
    direction: EntryDirection
    amount_cents: int
    currency: str
    balance_after_cents: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DisputeDetail:
    id: uuid.UUID
    original_transaction_id: uuid.UUID
    customer_account_id: uuid.UUID
    customer_name: str
    merchant_account_id: uuid.UUID
    merchant_name: str
    amount_cents: int
    currency: str
    reason: str
    status: DisputeStatus
    evidence_summary: str | None
    resolution_note: str | None
    hold_transaction_id: uuid.UUID
    resolution_transaction_id: uuid.UUID | None
    version: int
    sla_deadline_at: datetime
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    ledger_entries: tuple[LinkedLedgerEntry, ...]


class DisputeService:
    def __init__(self, ledger_service: LedgerService | None = None) -> None:
        self._ledger = ledger_service or LedgerService()

    async def open_dispute(
        self,
        session: AsyncSession,
        *,
        original_transaction_id: uuid.UUID,
        reason: str,
        sla_days: int = DEFAULT_SLA_DAYS,
    ) -> DisputeDetail:
        cleaned_reason = reason.strip()
        if not cleaned_reason:
            raise DisputeError("dispute reason is required")

        orig_tx = await session.scalar(
            select(LedgerTransaction).where(LedgerTransaction.id == original_transaction_id)
        )
        if orig_tx is None:
            raise DisputeNotFoundError(f"transaction not found: {original_transaction_id}")
        if orig_tx.tx_type != str(TransactionType.TRANSFER):
            raise DisputeError("only standard customer to merchant transfers can be disputed")

        existing = await session.scalar(
            select(Dispute).where(Dispute.original_transaction_id == original_transaction_id)
        )
        if existing is not None:
            raise DuplicateDisputeError(
                f"dispute already exists for transaction {original_transaction_id}"
            )

        escrow = await session.scalar(
            select(Account).where(Account.code == ESCROW_ACCOUNT_CODE)
        )
        if escrow is None:
            raise DisputeError(f"escrow account {ESCROW_ACCOUNT_CODE} is missing")

        now = datetime.now(UTC)
        hold_result = await self._ledger.post_transfer(
            session,
            TransferRequest(
                idempotency_key=f"dispute:hold:{orig_tx.id}",
                source_account_id=orig_tx.destination_account_id,
                destination_account_id=escrow.id,
                amount_cents=orig_tx.amount_cents,
                currency=orig_tx.currency,
                tx_type=TransactionType.DISPUTE_HOLD,
                reference=f"Dispute escrow hold for tx {orig_tx.id}",
            ),
            commit=False,
            record_outbox=False,
        )

        dispute_id = uuid.uuid4()
        dispute = Dispute(
            id=dispute_id,
            original_transaction_id=orig_tx.id,
            customer_account_id=orig_tx.source_account_id,
            merchant_account_id=orig_tx.destination_account_id,
            amount_cents=orig_tx.amount_cents,
            currency=orig_tx.currency,
            reason=cleaned_reason,
            status=str(DisputeStatus.OPEN),
            hold_transaction_id=hold_result.transaction_id,
            version=1,
            sla_deadline_at=compute_sla_deadline(now, sla_days=sla_days),
            created_at=now,
            updated_at=now,
        )
        session.add(dispute)
        session.add(
            OutboxEvent(
                id=uuid.uuid4(),
                aggregate_type="dispute",
                aggregate_id=dispute_id,
                event_type="dispute.opened",
                payload={
                    "dispute_id": str(dispute_id),
                    "original_transaction_id": str(orig_tx.id),
                    "hold_transaction_id": str(hold_result.transaction_id),
                    "amount_cents": orig_tx.amount_cents,
                    "status": str(DisputeStatus.OPEN),
                    "sla_deadline_at": dispute.sla_deadline_at.isoformat(),
                },
                created_at=now,
            )
        )

        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise DuplicateDisputeError(
                f"dispute already exists for transaction {original_transaction_id}"
            ) from exc

        logger.info(
            "dispute_opened",
            dispute_id=str(dispute_id),
            original_transaction_id=str(orig_tx.id),
            amount_cents=orig_tx.amount_cents,
        )
        return await self.get_dispute(session, dispute_id)

    async def request_evidence(
        self,
        session: AsyncSession,
        dispute_id: uuid.UUID,
        *,
        expected_version: int | None = None,
    ) -> DisputeDetail:
        dispute = await self._lock_dispute(session, dispute_id, expected_version)
        current = DisputeStatus(dispute.status)
        validate_transition(current, DisputeStatus.EVIDENCE_REQUESTED)

        now = datetime.now(UTC)
        dispute.status = str(DisputeStatus.EVIDENCE_REQUESTED)
        dispute.version += 1
        dispute.updated_at = now

        session.add(
            OutboxEvent(
                id=uuid.uuid4(),
                aggregate_type="dispute",
                aggregate_id=dispute.id,
                event_type="dispute.evidence_requested",
                payload={
                    "dispute_id": str(dispute.id),
                    "status": dispute.status,
                    "version": dispute.version,
                },
                created_at=now,
            )
        )
        await session.commit()
        return await self.get_dispute(session, dispute_id)

    async def submit_evidence(
        self,
        session: AsyncSession,
        dispute_id: uuid.UUID,
        *,
        evidence_summary: str,
        expected_version: int | None = None,
    ) -> DisputeDetail:
        cleaned = evidence_summary.strip()
        if not cleaned:
            raise DisputeError("evidence_summary is required")

        dispute = await self._lock_dispute(session, dispute_id, expected_version)
        current = DisputeStatus(dispute.status)
        validate_transition(current, DisputeStatus.UNDER_REVIEW)

        now = datetime.now(UTC)
        dispute.status = str(DisputeStatus.UNDER_REVIEW)
        dispute.evidence_summary = cleaned
        dispute.version += 1
        dispute.updated_at = now

        session.add(
            OutboxEvent(
                id=uuid.uuid4(),
                aggregate_type="dispute",
                aggregate_id=dispute.id,
                event_type="dispute.evidence_submitted",
                payload={
                    "dispute_id": str(dispute.id),
                    "status": dispute.status,
                    "version": dispute.version,
                },
                created_at=now,
            )
        )
        await session.commit()
        return await self.get_dispute(session, dispute_id)

    async def resolve_dispute(
        self,
        session: AsyncSession,
        dispute_id: uuid.UUID,
        *,
        outcome: DisputeOutcome,
        resolution_note: str = "",
        expected_version: int | None = None,
    ) -> DisputeDetail:
        dispute = await self._lock_dispute(session, dispute_id, expected_version)
        current = DisputeStatus(dispute.status)
        target = outcome_to_status(outcome)
        validate_transition(current, target)

        await self._apply_resolution(
            session,
            dispute,
            outcome=outcome,
            resolution_note=resolution_note,
            now=datetime.now(UTC),
        )
        await session.commit()
        return await self.get_dispute(session, dispute_id)

    async def expire_overdue_disputes(
        self,
        session: AsyncSession,
        *,
        now: datetime | None = None,
    ) -> list[uuid.UUID]:
        check_time = now or datetime.now(UTC)
        overdue = (
            await session.scalars(
                select(Dispute)
                .where(
                    Dispute.status.in_([str(s) for s in SLA_EXPIRABLE_STATUSES]),
                    Dispute.sla_deadline_at <= check_time,
                )
                .order_by(Dispute.sla_deadline_at.asc())
                .with_for_update(skip_locked=True)
            )
        ).all()

        expired_ids: list[uuid.UUID] = []
        for dispute in overdue:
            await self._apply_resolution(
                session,
                dispute,
                outcome=DisputeOutcome.CUSTOMER_WIN,
                resolution_note="Automatic SLA expiry after 15 day merchant response window",
                now=check_time,
            )
            expired_ids.append(dispute.id)

        if expired_ids:
            await session.commit()
            logger.info("disputes_sla_expired", count=len(expired_ids))
        return expired_ids

    async def get_dispute(self, session: AsyncSession, dispute_id: uuid.UUID) -> DisputeDetail:
        dispute = await session.scalar(select(Dispute).where(Dispute.id == dispute_id))
        if dispute is None:
            raise DisputeNotFoundError(f"dispute not found: {dispute_id}")
        details = await self._hydrate_disputes(session, [dispute])
        return details[0]

    async def list_disputes(self, session: AsyncSession, limit: int = 50) -> list[DisputeDetail]:
        rows = (
            await session.scalars(
                select(Dispute).order_by(Dispute.created_at.desc()).limit(limit)
            )
        ).all()
        return await self._hydrate_disputes(session, list(rows))

    async def _lock_dispute(
        self,
        session: AsyncSession,
        dispute_id: uuid.UUID,
        expected_version: int | None,
    ) -> Dispute:
        dispute = await session.scalar(
            select(Dispute).where(Dispute.id == dispute_id).with_for_update()
        )
        if dispute is None:
            raise DisputeNotFoundError(f"dispute not found: {dispute_id}")
        if expected_version is not None and dispute.version != expected_version:
            raise OptimisticLockError(
                f"dispute version conflict: expected={expected_version} actual={dispute.version}"
            )
        return dispute

    async def _apply_resolution(
        self,
        session: AsyncSession,
        dispute: Dispute,
        *,
        outcome: DisputeOutcome,
        resolution_note: str,
        now: datetime,
    ) -> None:
        escrow = await session.scalar(
            select(Account).where(Account.code == ESCROW_ACCOUNT_CODE)
        )
        if escrow is None:
            raise DisputeError(f"escrow account {ESCROW_ACCOUNT_CODE} is missing")

        if outcome == DisputeOutcome.CUSTOMER_WIN:
            destination_id = dispute.customer_account_id
            tx_type = TransactionType.DISPUTE_REVERSAL
            target_status = DisputeStatus.RESOLVED_CUSTOMER_WIN
            default_note = "Resolved in customer favor with full escrow reversal"
        else:
            destination_id = dispute.merchant_account_id
            tx_type = TransactionType.DISPUTE_RELEASE
            target_status = DisputeStatus.RESOLVED_MERCHANT_WIN
            default_note = "Resolved in merchant favor with escrow release"

        settlement = await self._ledger.post_transfer(
            session,
            TransferRequest(
                idempotency_key=f"dispute:resolve:{dispute.id}",
                source_account_id=escrow.id,
                destination_account_id=destination_id,
                amount_cents=dispute.amount_cents,
                currency=dispute.currency,
                tx_type=tx_type,
                reference=f"Dispute {dispute.id} settlement ({target_status.value})",
            ),
            commit=False,
            record_outbox=False,
        )

        dispute.status = str(target_status)
        dispute.resolution_transaction_id = settlement.transaction_id
        dispute.resolution_note = resolution_note.strip() or default_note
        dispute.resolved_at = now
        dispute.updated_at = now
        dispute.version += 1

        session.add(
            OutboxEvent(
                id=uuid.uuid4(),
                aggregate_type="dispute",
                aggregate_id=dispute.id,
                event_type="dispute.resolved",
                payload={
                    "dispute_id": str(dispute.id),
                    "status": dispute.status,
                    "resolution_transaction_id": str(settlement.transaction_id),
                    "amount_cents": dispute.amount_cents,
                    "version": dispute.version,
                },
                created_at=now,
            )
        )

    async def _hydrate_disputes(
        self, session: AsyncSession, disputes: list[Dispute]
    ) -> list[DisputeDetail]:
        if not disputes:
            return []

        tx_ids: set[uuid.UUID] = set()
        account_ids: set[uuid.UUID] = set()
        for disp in disputes:
            tx_ids.add(disp.original_transaction_id)
            tx_ids.add(disp.hold_transaction_id)
            if disp.resolution_transaction_id is not None:
                tx_ids.add(disp.resolution_transaction_id)
            account_ids.add(disp.customer_account_id)
            account_ids.add(disp.merchant_account_id)

        tx_rows = (
            await session.scalars(
                select(LedgerTransaction).where(LedgerTransaction.id.in_(tx_ids))
            )
        ).all()
        tx_type_by_id = {tx.id: tx.tx_type for tx in tx_rows}

        entry_rows = (
            await session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.transaction_id.in_(tx_ids))
                .order_by(LedgerEntry.created_at.asc(), LedgerEntry.direction.desc())
            )
        ).all()
        for entry in entry_rows:
            account_ids.add(entry.account_id)

        acct_rows = (
            await session.scalars(select(Account).where(Account.id.in_(account_ids)))
        ).all()
        acct_name_by_id = {acct.id: acct.name for acct in acct_rows}

        entries_by_tx: dict[uuid.UUID, list[LinkedLedgerEntry]] = {}
        for entry in entry_rows:
            entries_by_tx.setdefault(entry.transaction_id, []).append(
                LinkedLedgerEntry(
                    id=entry.id,
                    transaction_id=entry.transaction_id,
                    tx_type=tx_type_by_id.get(entry.transaction_id, "TRANSFER"),
                    account_id=entry.account_id,
                    account_name=acct_name_by_id.get(entry.account_id, str(entry.account_id)),
                    direction=EntryDirection(entry.direction),
                    amount_cents=entry.amount_cents,
                    currency=entry.currency,
                    balance_after_cents=entry.balance_after_cents,
                    created_at=entry.created_at,
                )
            )

        results: list[DisputeDetail] = []
        for disp in disputes:
            linked: list[LinkedLedgerEntry] = []
            for tid in (
                disp.original_transaction_id,
                disp.hold_transaction_id,
                disp.resolution_transaction_id,
            ):
                if tid is not None:
                    linked.extend(entries_by_tx.get(tid, []))
            results.append(
                DisputeDetail(
                    id=disp.id,
                    original_transaction_id=disp.original_transaction_id,
                    customer_account_id=disp.customer_account_id,
                    customer_name=acct_name_by_id.get(
                        disp.customer_account_id, str(disp.customer_account_id)
                    ),
                    merchant_account_id=disp.merchant_account_id,
                    merchant_name=acct_name_by_id.get(
                        disp.merchant_account_id, str(disp.merchant_account_id)
                    ),
                    amount_cents=disp.amount_cents,
                    currency=disp.currency,
                    reason=disp.reason,
                    status=DisputeStatus(disp.status),
                    evidence_summary=disp.evidence_summary,
                    resolution_note=disp.resolution_note,
                    hold_transaction_id=disp.hold_transaction_id,
                    resolution_transaction_id=disp.resolution_transaction_id,
                    version=disp.version,
                    sla_deadline_at=disp.sla_deadline_at,
                    created_at=disp.created_at,
                    updated_at=disp.updated_at,
                    resolved_at=disp.resolved_at,
                    ledger_entries=tuple(linked),
                )
            )
        return results
