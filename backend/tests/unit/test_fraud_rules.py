from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.fraud.engine import FraudRuleCode, FraudSeverity, TransferSample, evaluate_fraud_rules


def test_card_testing_burst_rule() -> None:
    acct_id = uuid.uuid4()
    other_acct = uuid.uuid4()
    base = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

    history = [
        TransferSample(uuid.uuid4(), acct_id, 200, base - timedelta(seconds=90)),
        TransferSample(uuid.uuid4(), other_acct, 150, base - timedelta(seconds=10)),
        TransferSample(uuid.uuid4(), acct_id, 150, base - timedelta(seconds=40)),
        TransferSample(uuid.uuid4(), acct_id, 250, base - timedelta(seconds=30)),
        TransferSample(uuid.uuid4(), acct_id, 300, base - timedelta(seconds=20)),
        TransferSample(uuid.uuid4(), acct_id, 450, base - timedelta(seconds=10)),
    ]
    current = TransferSample(uuid.uuid4(), acct_id, 500, base)

    signals = evaluate_fraud_rules(history, current)
    codes = {s.rule_code: s for s in signals}
    assert FraudRuleCode.CARD_TESTING_BURST in codes
    assert codes[FraudRuleCode.CARD_TESTING_BURST].severity == FraudSeverity.HIGH
    assert FraudRuleCode.HIGH_VELOCITY_SPIKE not in codes


def test_high_velocity_spike_rule() -> None:
    acct_id = uuid.uuid4()
    base = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

    history = [
        TransferSample(uuid.uuid4(), acct_id, 1_200 + i * 100, base - timedelta(seconds=50 - i))
        for i in range(9)
    ]
    current = TransferSample(uuid.uuid4(), acct_id, 3_500, base)

    signals = evaluate_fraud_rules(history, current)
    codes = {s.rule_code: s for s in signals}
    assert FraudRuleCode.HIGH_VELOCITY_SPIKE in codes
    assert codes[FraudRuleCode.HIGH_VELOCITY_SPIKE].severity == FraudSeverity.CRITICAL


def test_duplicate_amount_streak_rule() -> None:
    acct_id = uuid.uuid4()
    base = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

    history = [
        TransferSample(uuid.uuid4(), acct_id, 7_500, base - timedelta(seconds=100)),
        TransferSample(uuid.uuid4(), acct_id, 7_500, base - timedelta(seconds=50)),
    ]
    current = TransferSample(uuid.uuid4(), acct_id, 7_500, base)

    signals = evaluate_fraud_rules(history, current)
    codes = {s.rule_code: s for s in signals}
    assert FraudRuleCode.DUPLICATE_AMOUNT_STREAK in codes
    assert codes[FraudRuleCode.DUPLICATE_AMOUNT_STREAK].severity == FraudSeverity.MEDIUM
