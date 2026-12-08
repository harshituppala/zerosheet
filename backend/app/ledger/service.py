from __future__ import annotations

import uuid
from datetime import UTC, datetime

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, LedgerEntry, LedgerTransaction, OutboxEvent
from app.ledger.idempotency import compute_request_hash
from app.ledger.types import (
    AccountNotFoundError,
    EntryDirection,
    IdempotencyConflictError,
    InvalidTransferError,
    LedgerEntryRecord,
    TransactionType,
    TransferRequest,
    TransferResult,
    compute_post_balances,
)

logger = structlog.get_logger(__name__)


class LedgerService:
    async def post_transfer(
        self,
        session: AsyncSession,
        request: TransferRequest,
        *,
        commit: bool = True,
        record_outbox: bool = True,
    ) -> TransferResult:
        self._validate_request(request)
        request_hash = compute_request_hash(request)
        currency = request.currency.upper().strip()

        # Advisory lock on idempotency_key serializes concurrent retries for the same key
        # before any account row locks are acquired, preserving strict lock hierarchy.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:idem_key, 0))"),
            {"idem_key": request.idempotency_key},
        )

        existing = await session.scalar(
            select(LedgerTransaction).where(
                LedgerTransaction.idempotency_key == request.idempotency_key
            )
        )
        if existing is not None:
            if existing.request_hash != request_hash:
                raise IdempotencyConflictError(
                    f"idempotency key {request.idempotency_key} reused with a different payload"
                )
            existing_entries = (
                await session.scalars(
                    select(LedgerEntry)
                    .where(LedgerEntry.transaction_id == existing.id)
                    .order_by(LedgerEntry.direction.asc(), LedgerEntry.id.asc())
                )
            ).all()
            if commit:
                await session.commit()
            return self._to_transfer_result(existing, list(existing_entries), replayed=True)

        # Deterministic ascending UUID order prevents AB-BA deadlocks across opposing transfers.
        ordered_ids = sorted([request.source_account_id, request.destination_account_id])
        locked_rows = (
            await session.scalars(
                select(Account)
                .where(Account.id.in_(ordered_ids))
                .order_by(Account.id.asc())
                .with_for_update()
            )
        ).all()
        accounts_by_id = {acct.id: acct for acct in locked_rows}

        source = accounts_by_id.get(request.source_account_id)
        destination = accounts_by_id.get(request.destination_account_id)
        if source is None:
            raise AccountNotFoundError(f"source account not found: {request.source_account_id}")
        if destination is None:
            raise AccountNotFoundError(
                f"destination account not found: {request.destination_account_id}"
            )
        if source.currency != currency or destination.currency != currency:
            raise InvalidTransferError(
                f"currency mismatch: expected {currency}, "
                f"source={source.currency}, destination={destination.currency}"
            )

        next_source_balance, next_dest_balance = compute_post_balances(
            source.balance_cents,
            destination.balance_cents,
            request.amount_cents,
            allow_negative_source=source.allow_negative,
        )

        now = datetime.now(UTC)
        tx_id = uuid.uuid4()
        tx = LedgerTransaction(
            id=tx_id,
            idempotency_key=request.idempotency_key,
            request_hash=request_hash,
            tx_type=str(request.tx_type),
            source_account_id=source.id,
            destination_account_id=destination.id,
            amount_cents=request.amount_cents,
            currency=currency,
            reference=request.reference.strip(),
            status="POSTED",
            created_at=now,
        )

        debit_entry = LedgerEntry(
            id=uuid.uuid4(),
            transaction_id=tx_id,
            account_id=source.id,
            direction=str(EntryDirection.DEBIT),
            amount_cents=request.amount_cents,
            currency=currency,
            balance_after_cents=next_source_balance,
            created_at=now,
        )
        credit_entry = LedgerEntry(
            id=uuid.uuid4(),
            transaction_id=tx_id,
            account_id=destination.id,
            direction=str(EntryDirection.CREDIT),
            amount_cents=request.amount_cents,
            currency=currency,
            balance_after_cents=next_dest_balance,
            created_at=now,
        )

        source.balance_cents = next_source_balance
        source.version += 1
        source.updated_at = now
        destination.balance_cents = next_dest_balance
        destination.version += 1
        destination.updated_at = now

        session.add(tx)
        await session.flush()
        session.add_all([debit_entry, credit_entry])

        if record_outbox:
            outbox_event = OutboxEvent(
                id=uuid.uuid4(),
                aggregate_type="ledger_transaction",
                aggregate_id=tx_id,
                event_type="transfer.posted",
                payload={
                    "transaction_id": str(tx_id),
                    "idempotency_key": request.idempotency_key,
                    "tx_type": str(request.tx_type),
                    "source_account_id": str(source.id),
                    "source_account_name": source.name,
                    "destination_account_id": str(destination.id),
                    "destination_account_name": destination.name,
                    "amount_cents": request.amount_cents,
                    "currency": currency,
                    "reference": tx.reference,
                    "created_at": now.isoformat(),
                },
                created_at=now,
            )
            session.add(outbox_event)

        if commit:
            await session.commit()
        else:
            await session.flush()

        logger.info(
            "ledger_transfer_posted",
            transaction_id=str(tx_id),
            tx_type=str(request.tx_type),
            amount_cents=request.amount_cents,
            source_account_id=str(source.id),
            destination_account_id=str(destination.id),
        )
        return self._to_transfer_result(tx, [debit_entry, credit_entry], replayed=False)

    def _validate_request(self, request: TransferRequest) -> None:
        if not request.idempotency_key or not request.idempotency_key.strip():
            raise InvalidTransferError("idempotency_key is required")
        if len(request.idempotency_key) > 128:
            raise InvalidTransferError("idempotency_key exceeds 128 characters")
        if request.source_account_id == request.destination_account_id:
            raise InvalidTransferError("source and destination accounts must differ")
        if (
            not isinstance(request.amount_cents, int)
            or isinstance(request.amount_cents, bool)
            or request.amount_cents <= 0
        ):
            raise InvalidTransferError("amount_cents must be a positive integer")
        if len(request.currency.strip()) != 3:
            raise InvalidTransferError("currency must be a 3 letter ISO code")

    def _to_transfer_result(
        self,
        tx: LedgerTransaction,
        entries: list[LedgerEntry],
        *,
        replayed: bool,
    ) -> TransferResult:
        return TransferResult(
            transaction_id=tx.id,
            idempotency_key=tx.idempotency_key,
            tx_type=TransactionType(tx.tx_type),
            source_account_id=tx.source_account_id,
            destination_account_id=tx.destination_account_id,
            amount_cents=tx.amount_cents,
            currency=tx.currency,
            reference=tx.reference,
            status=tx.status,
            created_at=tx.created_at,
            entries=tuple(
                LedgerEntryRecord(
                    id=entry.id,
                    transaction_id=entry.transaction_id,
                    account_id=entry.account_id,
                    direction=EntryDirection(entry.direction),
                    amount_cents=entry.amount_cents,
                    currency=entry.currency,
                    balance_after_cents=entry.balance_after_cents,
                    created_at=entry.created_at,
                )
                for entry in entries
            ),
            replayed=replayed,
        )
