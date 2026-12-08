from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account
from app.ledger.service import LedgerService
from app.ledger.types import AccountType, TransactionType, TransferRequest

CLEARING_ACCOUNT_CODE = "clearing:harbourview"
ESCROW_ACCOUNT_CODE = "escrow:avalon_hold"


@dataclass(frozen=True, slots=True)
class SeedAccountSpec:
    code: str
    name: str
    account_type: AccountType
    allow_negative: bool
    initial_funding_cents: int


SEED_ACCOUNTS: tuple[SeedAccountSpec, ...] = (
    SeedAccountSpec(
        code=CLEARING_ACCOUNT_CODE,
        name="Harbourview Clearing",
        account_type=AccountType.LIABILITY,
        allow_negative=True,
        initial_funding_cents=0,
    ),
    SeedAccountSpec(
        code=ESCROW_ACCOUNT_CODE,
        name="Avalon Escrow Hold",
        account_type=AccountType.ESCROW,
        allow_negative=False,
        initial_funding_cents=0,
    ),
    SeedAccountSpec(
        code="merchant:quidi_vidi_coffee",
        name="Quidi Vidi Coffee Co",
        account_type=AccountType.ASSET,
        allow_negative=False,
        initial_funding_cents=5_000_000,
    ),
    SeedAccountSpec(
        code="merchant:cabot_marine",
        name="Cabot Marine Supply",
        account_type=AccountType.ASSET,
        allow_negative=False,
        initial_funding_cents=5_000_000,
    ),
    SeedAccountSpec(
        code="customer:nadia_patel",
        name="Nadia Patel",
        account_type=AccountType.ASSET,
        allow_negative=False,
        initial_funding_cents=2_500_000,
    ),
    SeedAccountSpec(
        code="customer:devon_macleod",
        name="Devon MacLeod",
        account_type=AccountType.ASSET,
        allow_negative=False,
        initial_funding_cents=2_500_000,
    ),
    SeedAccountSpec(
        code="customer:chloe_arsenault",
        name="Chloe Arsenault",
        account_type=AccountType.ASSET,
        allow_negative=False,
        initial_funding_cents=2_500_000,
    ),
    SeedAccountSpec(
        code="customer:liam_oconnor",
        name="Liam O'Connor",
        account_type=AccountType.ASSET,
        allow_negative=False,
        initial_funding_cents=2_500_000,
    ),
)

SEED_PURCHASES: tuple[tuple[str, str, str, int, str], ...] = (
    (
        "seed:purchase:001",
        "customer:nadia_patel",
        "merchant:quidi_vidi_coffee",
        1_850,
        "Roastery espresso order #QV-4102",
    ),
    (
        "seed:purchase:002",
        "customer:devon_macleod",
        "merchant:cabot_marine",
        24_500,
        "Marine VHF handset order #CM-9081",
    ),
    (
        "seed:purchase:003",
        "customer:chloe_arsenault",
        "merchant:quidi_vidi_coffee",
        3_275,
        "Wholesale coffee beans #QV-4119",
    ),
    (
        "seed:purchase:004",
        "customer:liam_oconnor",
        "merchant:cabot_marine",
        18_900,
        "Deck hardware kit #CM-9104",
    ),
)


async def seed_initial_ledger(session: AsyncSession) -> dict[str, Account]:
    """Create Atlantic Canadian accounts and balanced genesis funding idempotently."""
    existing_rows = (await session.scalars(select(Account))).all()
    by_code: dict[str, Account] = {acct.code: acct for acct in existing_rows}

    created_any = False
    for spec in SEED_ACCOUNTS:
        if spec.code not in by_code:
            account = Account(
                id=uuid.uuid5(uuid.NAMESPACE_URL, f"ledgerpulse:{spec.code}"),
                code=spec.code,
                name=spec.name,
                account_type=str(spec.account_type),
                currency="CAD",
                balance_cents=0,
                allow_negative=spec.allow_negative,
                version=1,
            )
            session.add(account)
            by_code[spec.code] = account
            created_any = True

    if created_any:
        await session.commit()

    ledger_service = LedgerService()
    clearing = by_code[CLEARING_ACCOUNT_CODE]

    for spec in SEED_ACCOUNTS:
        if spec.initial_funding_cents <= 0:
            continue
        target = by_code[spec.code]
        await ledger_service.post_transfer(
            session,
            TransferRequest(
                idempotency_key=f"seed:genesis:{spec.code}",
                source_account_id=clearing.id,
                destination_account_id=target.id,
                amount_cents=spec.initial_funding_cents,
                currency="CAD",
                tx_type=TransactionType.GENESIS_FUNDING,
                reference=f"Genesis clearing settlement for {spec.name}",
            ),
            record_outbox=False,
        )

    for idem_key, customer_code, merchant_code, amount_cents, reference in SEED_PURCHASES:
        await ledger_service.post_transfer(
            session,
            TransferRequest(
                idempotency_key=idem_key,
                source_account_id=by_code[customer_code].id,
                destination_account_id=by_code[merchant_code].id,
                amount_cents=amount_cents,
                currency="CAD",
                tx_type=TransactionType.TRANSFER,
                reference=reference,
            ),
            record_outbox=False,
        )

    refreshed = (await session.scalars(select(Account))).all()
    return {acct.code: acct for acct in refreshed}
