from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ledger.types import InvariantReport


async def verify_ledger_invariants(
    session: AsyncSession,
    *,
    duplicate_blocks: int = 0,
) -> InvariantReport:
    """Verify double entry conservation and account balance integrity across the full database."""
    # These scan whole tables, which is instant on demo data. With real volume
    # they'd need to run incrementally from a checkpoint.
    totals_row = (
        await session.execute(
            text(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN direction = 'DEBIT' THEN amount_cents ELSE 0 END), 0)
                        AS total_debits_cents,
                    COALESCE(SUM(CASE WHEN direction = 'CREDIT' THEN amount_cents ELSE 0 END), 0)
                        AS total_credits_cents,
                    COUNT(*) AS total_entries
                FROM ledger_entries
                """
            )
        )
    ).one()

    total_debits = int(totals_row.total_debits_cents)
    total_credits = int(totals_row.total_credits_cents)
    total_entries = int(totals_row.total_entries)
    drift_cents = abs(total_debits - total_credits)

    acct_row = (
        await session.execute(
            text(
                """
                SELECT
                    COALESCE(SUM(balance_cents), 0) AS sum_balances,
                    COUNT(*) FILTER (
                        WHERE NOT allow_negative AND balance_cents < 0
                    ) AS negative_asset_accounts
                FROM accounts
                """
            )
        )
    ).one()
    sum_account_balances = int(acct_row.sum_balances)
    negative_asset_accounts = int(acct_row.negative_asset_accounts)

    unbalanced_tx = int(
        (
            await session.execute(
                text(
                    """
                    SELECT COUNT(*) FROM (
                        SELECT
                            lt.id,
                            COALESCE(SUM(
                                CASE WHEN le.direction = 'DEBIT'
                                    THEN le.amount_cents ELSE 0 END
                            ), 0) AS debits,
                            COALESCE(SUM(
                                CASE WHEN le.direction = 'CREDIT'
                                    THEN le.amount_cents ELSE 0 END
                            ), 0) AS credits,
                            COUNT(le.id) AS entry_count
                        FROM ledger_transactions lt
                        LEFT JOIN ledger_entries le ON le.transaction_id = lt.id
                        GROUP BY lt.id
                        HAVING
                            COALESCE(SUM(
                                CASE WHEN le.direction = 'DEBIT'
                                    THEN le.amount_cents ELSE 0 END
                            ), 0) <> COALESCE(SUM(
                                CASE WHEN le.direction = 'CREDIT'
                                    THEN le.amount_cents ELSE 0 END
                            ), 0)
                            OR COUNT(le.id) < 2
                    ) unbalanced
                    """
                )
            )
        ).scalar_one()
    )

    mismatched_accounts = int(
        (
            await session.execute(
                text(
                    """
                    SELECT COUNT(*) FROM (
                        SELECT
                            a.id,
                            a.balance_cents,
                            COALESCE(SUM(
                                CASE
                                    WHEN le.direction = 'CREDIT' THEN le.amount_cents
                                    WHEN le.direction = 'DEBIT' THEN -le.amount_cents
                                    ELSE 0
                                END
                            ), 0) AS computed_balance
                        FROM accounts a
                        LEFT JOIN ledger_entries le ON le.account_id = a.id
                        GROUP BY a.id, a.balance_cents
                        HAVING a.balance_cents <> COALESCE(SUM(
                            CASE
                                WHEN le.direction = 'CREDIT' THEN le.amount_cents
                                WHEN le.direction = 'DEBIT' THEN -le.amount_cents
                                ELSE 0
                            END
                        ), 0)
                    ) mismatched
                    """
                )
            )
        ).scalar_one()
    )

    dup_keys = int(
        (
            await session.execute(
                text(
                    """
                    SELECT COUNT(*) FROM (
                        SELECT idempotency_key
                        FROM ledger_transactions
                        GROUP BY idempotency_key
                        HAVING COUNT(*) > 1
                    ) dups
                    """
                )
            )
        ).scalar_one()
    )

    total_transactions = int(
        (await session.execute(text("SELECT COUNT(*) FROM ledger_transactions"))).scalar_one()
    )
    unpublished_outbox = int(
        (
            await session.execute(
                text("SELECT COUNT(*) FROM outbox_events WHERE published_at IS NULL")
            )
        ).scalar_one()
    )

    verified = (
        drift_cents == 0
        and sum_account_balances == 0
        and unbalanced_tx == 0
        and mismatched_accounts == 0
        and negative_asset_accounts == 0
        and dup_keys == 0
    )

    return InvariantReport(
        verified=verified,
        total_debits_cents=total_debits,
        total_credits_cents=total_credits,
        drift_cents=drift_cents,
        sum_account_balances_cents=sum_account_balances,
        unbalanced_transactions=unbalanced_tx,
        mismatched_account_balances=mismatched_accounts,
        negative_asset_accounts=negative_asset_accounts,
        duplicate_idempotency_keys=dup_keys,
        total_transactions=total_transactions,
        total_entries=total_entries,
        unpublished_outbox_events=unpublished_outbox,
        duplicate_blocks=duplicate_blocks,
    )
