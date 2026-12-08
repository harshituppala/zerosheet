from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class AccountType(StrEnum):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    ESCROW = "ESCROW"


class TransactionType(StrEnum):
    GENESIS_FUNDING = "GENESIS_FUNDING"
    TRANSFER = "TRANSFER"
    DISPUTE_HOLD = "DISPUTE_HOLD"
    DISPUTE_REVERSAL = "DISPUTE_REVERSAL"
    DISPUTE_RELEASE = "DISPUTE_RELEASE"


class EntryDirection(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class LedgerError(Exception):
    """Base error for ledger domain failures."""


class AccountNotFoundError(LedgerError):
    """Raised when a referenced account does not exist."""


class InvalidTransferError(LedgerError):
    """Raised when a transfer violates structural accounting rules."""


class InsufficientFundsError(LedgerError):
    """Raised when a non-negative account lacks funds for a debit."""


class IdempotencyConflictError(LedgerError):
    """Raised when an idempotency key is reused with a different payload."""


@dataclass(frozen=True, slots=True)
class TransferRequest:
    idempotency_key: str
    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID
    amount_cents: int
    currency: str = "CAD"
    tx_type: TransactionType = TransactionType.TRANSFER
    reference: str = ""


@dataclass(frozen=True, slots=True)
class LedgerEntryRecord:
    id: uuid.UUID
    transaction_id: uuid.UUID
    account_id: uuid.UUID
    direction: EntryDirection
    amount_cents: int
    currency: str
    balance_after_cents: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TransferResult:
    transaction_id: uuid.UUID
    idempotency_key: str
    tx_type: TransactionType
    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID
    amount_cents: int
    currency: str
    reference: str
    status: str
    created_at: datetime
    entries: tuple[LedgerEntryRecord, ...]
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class InvariantReport:
    verified: bool
    total_debits_cents: int
    total_credits_cents: int
    drift_cents: int
    sum_account_balances_cents: int
    unbalanced_transactions: int
    mismatched_account_balances: int
    negative_asset_accounts: int
    duplicate_idempotency_keys: int
    total_transactions: int
    total_entries: int
    unpublished_outbox_events: int
    duplicate_blocks: int = 0


def compute_post_balances(
    source_balance_cents: int,
    destination_balance_cents: int,
    amount_cents: int,
    *,
    allow_negative_source: bool,
) -> tuple[int, int]:
    """Compute exact integer post-transfer balances with non-negative enforcement."""
    if not isinstance(amount_cents, int) or isinstance(amount_cents, bool):
        raise InvalidTransferError("amount_cents must be an integer")
    if amount_cents <= 0:
        raise InvalidTransferError("amount_cents must be strictly positive")
    next_source = source_balance_cents - amount_cents
    if not allow_negative_source and next_source < 0:
        raise InsufficientFundsError(
            f"insufficient funds: available={source_balance_cents} requested={amount_cents}"
        )
    next_dest = destination_balance_cents + amount_cents
    return next_source, next_dest


def verify_balanced_legs(legs: list[tuple[EntryDirection, int]]) -> bool:
    """Return True if legs contain positive amounts with equal debit and credit sums."""
    if len(legs) < 2:
        return False
    debit_total = 0
    credit_total = 0
    for direction, amount in legs:
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            return False
        if direction == EntryDirection.DEBIT:
            debit_total += amount
        elif direction == EntryDirection.CREDIT:
            credit_total += amount
        else:
            return False
    return debit_total > 0 and debit_total == credit_total
