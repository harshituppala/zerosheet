from __future__ import annotations

import uuid

import pytest

from app.ledger.idempotency import compute_request_hash
from app.ledger.types import (
    EntryDirection,
    InsufficientFundsError,
    InvalidTransferError,
    TransactionType,
    TransferRequest,
    compute_post_balances,
    verify_balanced_legs,
)
from app.telemetry.metrics import compute_percentile


def test_compute_post_balances_enforces_non_negative_asset_accounts() -> None:
    src_after, dst_after = compute_post_balances(
        10_000, 5_000, 3_250, allow_negative_source=False
    )
    assert src_after == 6_750
    assert dst_after == 8_250

    with pytest.raises(InsufficientFundsError):
        compute_post_balances(1_000, 0, 1_001, allow_negative_source=False)


def test_compute_post_balances_allows_negative_clearing_account() -> None:
    src_after, dst_after = compute_post_balances(0, 0, 250_000, allow_negative_source=True)
    assert src_after == -250_000
    assert dst_after == 250_000
    assert src_after + dst_after == 0


def test_compute_post_balances_rejects_non_positive_and_non_integer_amounts() -> None:
    with pytest.raises(InvalidTransferError):
        compute_post_balances(10_000, 0, 0, allow_negative_source=False)
    with pytest.raises(InvalidTransferError):
        compute_post_balances(10_000, 0, -50, allow_negative_source=False)
    with pytest.raises(InvalidTransferError):
        compute_post_balances(10_000, 0, True, allow_negative_source=False)
    with pytest.raises(InvalidTransferError):
        compute_post_balances(10_000, 0, 10.5, allow_negative_source=False)  # type: ignore[arg-type]


def test_verify_balanced_legs() -> None:
    assert verify_balanced_legs(
        [(EntryDirection.DEBIT, 1_500), (EntryDirection.CREDIT, 1_500)]
    )
    assert verify_balanced_legs(
        [
            (EntryDirection.DEBIT, 1_500),
            (EntryDirection.CREDIT, 1_000),
            (EntryDirection.CREDIT, 500),
        ]
    )
    assert not verify_balanced_legs(
        [(EntryDirection.DEBIT, 1_500), (EntryDirection.CREDIT, 1_499)]
    )
    assert not verify_balanced_legs([(EntryDirection.DEBIT, 1_500)])
    assert not verify_balanced_legs(
        [(EntryDirection.DEBIT, 0), (EntryDirection.CREDIT, 0)]
    )


def test_compute_request_hash_is_canonical_and_sensitive_to_payload() -> None:
    src = uuid.uuid4()
    dst = uuid.uuid4()
    req_a = TransferRequest(
        idempotency_key="k1",
        source_account_id=src,
        destination_account_id=dst,
        amount_cents=4_200,
        currency="cad",
        tx_type=TransactionType.TRANSFER,
        reference="  Order 104  ",
    )
    req_b = TransferRequest(
        idempotency_key="k2",
        source_account_id=src,
        destination_account_id=dst,
        amount_cents=4_200,
        currency="CAD",
        tx_type=TransactionType.TRANSFER,
        reference="Order 104",
    )
    req_diff_amount = TransferRequest(
        idempotency_key="k1",
        source_account_id=src,
        destination_account_id=dst,
        amount_cents=4_201,
        currency="CAD",
        tx_type=TransactionType.TRANSFER,
        reference="Order 104",
    )

    assert compute_request_hash(req_a) == compute_request_hash(req_b)
    assert compute_request_hash(req_a) != compute_request_hash(req_diff_amount)


def test_compute_percentile_interpolation() -> None:
    assert compute_percentile([], 95.0) == 0.0
    assert compute_percentile([12.5], 99.0) == 12.5
    samples = [float(i) for i in range(1, 101)]
    assert compute_percentile(samples, 50.0) == 50.5
    assert compute_percentile(samples, 95.0) == 95.05
    assert compute_percentile(samples, 99.0) == 99.01
