from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account


@pytest.mark.asyncio
async def test_http_idempotency_replay_and_conflict(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    nadia = await db_session.scalar(
        select(Account).where(Account.code == "customer:nadia_patel")
    )
    coffee = await db_session.scalar(
        select(Account).where(Account.code == "merchant:quidi_vidi_coffee")
    )
    assert nadia is not None and coffee is not None
    nadia_id = nadia.id
    coffee_id = coffee.id
    initial_nadia = nadia.balance_cents
    initial_coffee = coffee.balance_cents

    idem_key = f"http-idem-{uuid.uuid4().hex}"
    body = {
        "source_account_id": str(nadia_id),
        "destination_account_id": str(coffee_id),
        "amount_cents": 4_250,
        "currency": "CAD",
        "reference": "Espresso beans order",
    }

    first = await api_client.post(
        "/api/v1/transfers",
        json=body,
        headers={"Idempotency-Key": idem_key, "X-Request-ID": "req-test-001"},
    )
    assert first.status_code == 201
    assert first.headers["X-Request-ID"] == "req-test-001"
    first_data = first.json()
    assert first_data["replayed"] is False
    assert len(first_data["entries"]) == 2

    replay = await api_client.post(
        "/api/v1/transfers",
        json=body,
        headers={"Idempotency-Key": idem_key},
    )
    assert replay.status_code == 200
    replay_data = replay.json()
    assert replay_data["replayed"] is True
    assert replay_data["transaction_id"] == first_data["transaction_id"]

    mismatch = await api_client.post(
        "/api/v1/transfers",
        json={**body, "amount_cents": 9_999},
        headers={"Idempotency-Key": idem_key},
    )
    assert mismatch.status_code == 409

    db_session.expire_all()
    nadia_after = await db_session.get(Account, nadia_id)
    coffee_after = await db_session.get(Account, coffee_id)
    assert nadia_after is not None and coffee_after is not None
    assert nadia_after.balance_cents == initial_nadia - 4_250
    assert coffee_after.balance_cents == initial_coffee + 4_250

    inv = await api_client.get("/api/v1/ledger/invariants")
    assert inv.status_code == 200
    inv_data = inv.json()
    assert inv_data["verified"] is True
    assert inv_data["drift_cents"] == 0
    assert inv_data["duplicate_blocks"] == 1


@pytest.mark.asyncio
async def test_insufficient_funds_rejected_without_balance_mutation(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    nadia = await db_session.scalar(
        select(Account).where(Account.code == "customer:nadia_patel")
    )
    coffee = await db_session.scalar(
        select(Account).where(Account.code == "merchant:quidi_vidi_coffee")
    )
    assert nadia is not None and coffee is not None
    nadia_id = nadia.id
    coffee_id = coffee.id
    initial_balance = nadia.balance_cents

    resp = await api_client.post(
        "/api/v1/transfers",
        json={
            "source_account_id": str(nadia_id),
            "destination_account_id": str(coffee_id),
            "amount_cents": initial_balance + 1,
            "currency": "CAD",
            "reference": "Overdraft attempt",
        },
        headers={"Idempotency-Key": f"overdraft-{uuid.uuid4().hex}"},
    )
    assert resp.status_code == 422

    db_session.expire_all()
    nadia_after = await db_session.get(Account, nadia_id)
    assert nadia_after is not None
    assert nadia_after.balance_cents == initial_balance
