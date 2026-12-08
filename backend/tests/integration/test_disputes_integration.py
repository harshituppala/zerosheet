from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, Dispute, LedgerTransaction
from app.disputes.machine import DisputeOutcome, DisputeStatus, OptimisticLockError
from app.disputes.service import DisputeService
from app.ledger.invariants import verify_ledger_invariants
from app.ledger.seed import ESCROW_ACCOUNT_CODE


@pytest.mark.asyncio
async def test_dispute_customer_win_full_lifecycle_and_balanced_entries(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    orig_tx = await db_session.scalar(
        select(LedgerTransaction).where(LedgerTransaction.idempotency_key == "seed:purchase:001")
    )
    escrow = await db_session.scalar(select(Account).where(Account.code == ESCROW_ACCOUNT_CODE))
    assert orig_tx is not None and escrow is not None

    orig_tx_id = orig_tx.id
    orig_amount = orig_tx.amount_cents
    customer_id = orig_tx.source_account_id
    merchant_id = orig_tx.destination_account_id
    escrow_id = escrow.id

    customer_before = await db_session.get(Account, customer_id)
    merchant_before = await db_session.get(Account, merchant_id)
    assert customer_before is not None and merchant_before is not None
    cust_start = customer_before.balance_cents
    merch_start = merchant_before.balance_cents

    opened = await api_client.post(
        "/api/v1/disputes",
        json={
            "original_transaction_id": str(orig_tx_id),
            "reason": "Order never arrived",
        },
    )
    assert opened.status_code == 201
    d_open = opened.json()
    assert d_open["status"] == "OPEN"
    assert d_open["version"] == 1
    assert len(d_open["ledger_entries"]) == 4

    # Duplicate dispute for the same transfer must return 409 Conflict.
    dup = await api_client.post(
        "/api/v1/disputes",
        json={
            "original_transaction_id": str(orig_tx_id),
            "reason": "Duplicate claim",
        },
    )
    assert dup.status_code == 409

    db_session.expire_all()
    escrow_mid = await db_session.get(Account, escrow_id)
    merchant_mid = await db_session.get(Account, merchant_id)
    assert escrow_mid is not None and merchant_mid is not None
    assert escrow_mid.balance_cents == orig_amount
    assert merchant_mid.balance_cents == merch_start - orig_amount

    req_ev = await api_client.post(
        f"/api/v1/disputes/{d_open['id']}/request-evidence",
        json={"expected_version": 1},
    )
    assert req_ev.status_code == 200
    assert req_ev.json()["status"] == "EVIDENCE_REQUESTED"
    assert req_ev.json()["version"] == 2

    # Stale expected_version must be rejected with 409 Conflict.
    stale = await api_client.post(
        f"/api/v1/disputes/{d_open['id']}/submit-evidence",
        json={"evidence_summary": "Courier slip", "expected_version": 1},
    )
    assert stale.status_code == 409

    sub_ev = await api_client.post(
        f"/api/v1/disputes/{d_open['id']}/submit-evidence",
        json={"evidence_summary": "Tracking receipt missing signature", "expected_version": 2},
    )
    assert sub_ev.status_code == 200
    assert sub_ev.json()["status"] == "UNDER_REVIEW"
    assert sub_ev.json()["version"] == 3

    resolved = await api_client.post(
        f"/api/v1/disputes/{d_open['id']}/resolve",
        json={
            "outcome": "CUSTOMER_WIN",
            "resolution_note": "No proof of delivery provided",
            "expected_version": 3,
        },
    )
    assert resolved.status_code == 200
    d_final = resolved.json()
    assert d_final["status"] == "RESOLVED_CUSTOMER_WIN"
    assert d_final["version"] == 4
    assert len(d_final["ledger_entries"]) == 6

    db_session.expire_all()
    customer_after = await db_session.get(Account, customer_id)
    merchant_after = await db_session.get(Account, merchant_id)
    escrow_after = await db_session.get(Account, escrow_id)
    assert customer_after is not None and merchant_after is not None and escrow_after is not None
    assert customer_after.balance_cents == cust_start + orig_amount
    assert merchant_after.balance_cents == merch_start - orig_amount
    assert escrow_after.balance_cents == 0

    report = await verify_ledger_invariants(db_session)
    assert report.verified is True
    assert report.drift_cents == 0


@pytest.mark.asyncio
async def test_dispute_merchant_win_and_sla_auto_expiry(db_session: AsyncSession) -> None:
    service = DisputeService()

    tx_merchant_win = await db_session.scalar(
        select(LedgerTransaction).where(LedgerTransaction.idempotency_key == "seed:purchase:002")
    )
    tx_sla = await db_session.scalar(
        select(LedgerTransaction).where(LedgerTransaction.idempotency_key == "seed:purchase:003")
    )
    assert tx_merchant_win is not None and tx_sla is not None

    tx_mw_id = tx_merchant_win.id
    mw_merchant_id = tx_merchant_win.destination_account_id
    tx_sla_id = tx_sla.id
    tx_sla_amount = tx_sla.amount_cents
    sla_customer_id = tx_sla.source_account_id

    merchant_start = await db_session.get(Account, mw_merchant_id)
    assert merchant_start is not None
    merch_initial_bal = merchant_start.balance_cents

    disp_m = await service.open_dispute(
        db_session,
        original_transaction_id=tx_mw_id,
        reason="Unrecognized charge",
    )
    with pytest.raises(OptimisticLockError):
        await service.resolve_dispute(
            db_session,
            disp_m.id,
            outcome=DisputeOutcome.MERCHANT_WIN,
            expected_version=99,
        )

    disp_m_resolved = await service.resolve_dispute(
        db_session,
        disp_m.id,
        outcome=DisputeOutcome.MERCHANT_WIN,
        expected_version=1,
    )
    assert disp_m_resolved.status == DisputeStatus.RESOLVED_MERCHANT_WIN

    db_session.expire_all()
    merchant_end = await db_session.get(Account, mw_merchant_id)
    assert merchant_end is not None
    assert merchant_end.balance_cents == merch_initial_bal

    # Open a second dispute and simulate 16 days passing for SLA expiry.
    cust_sla = await db_session.get(Account, sla_customer_id)
    assert cust_sla is not None
    cust_sla_before = cust_sla.balance_cents

    disp_sla = await service.open_dispute(
        db_session,
        original_transaction_id=tx_sla_id,
        reason="Merchant unresponsive",
        sla_days=15,
    )
    expired_ids = await service.expire_overdue_disputes(
        db_session, now=datetime.now(UTC) + timedelta(days=16)
    )
    assert disp_sla.id in expired_ids

    db_session.expire_all()
    refreshed_row = await db_session.get(Dispute, disp_sla.id)
    cust_sla_after = await db_session.get(Account, sla_customer_id)
    assert refreshed_row is not None and cust_sla_after is not None
    assert refreshed_row.status == str(DisputeStatus.RESOLVED_CUSTOMER_WIN)
    assert cust_sla_after.balance_cents == cust_sla_before + tx_sla_amount

    report = await verify_ledger_invariants(db_session)
    assert report.verified is True
    assert report.drift_cents == 0
