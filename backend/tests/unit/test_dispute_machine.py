from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.disputes.machine import (
    DisputeError,
    DisputeOutcome,
    DisputeStatus,
    InvalidDisputeTransitionError,
    compute_sla_deadline,
    is_sla_expired,
    is_terminal,
    outcome_to_status,
    validate_transition,
)


def test_valid_dispute_state_transitions() -> None:
    validate_transition(DisputeStatus.OPEN, DisputeStatus.EVIDENCE_REQUESTED)
    validate_transition(DisputeStatus.EVIDENCE_REQUESTED, DisputeStatus.UNDER_REVIEW)
    validate_transition(DisputeStatus.UNDER_REVIEW, DisputeStatus.RESOLVED_CUSTOMER_WIN)
    validate_transition(DisputeStatus.UNDER_REVIEW, DisputeStatus.RESOLVED_MERCHANT_WIN)
    validate_transition(DisputeStatus.OPEN, DisputeStatus.RESOLVED_CUSTOMER_WIN)
    validate_transition(DisputeStatus.OPEN, DisputeStatus.RESOLVED_MERCHANT_WIN)
    validate_transition(DisputeStatus.EVIDENCE_REQUESTED, DisputeStatus.RESOLVED_CUSTOMER_WIN)


def test_illegal_dispute_state_transitions_are_rejected() -> None:
    illegal_pairs = [
        (DisputeStatus.OPEN, DisputeStatus.UNDER_REVIEW),
        (DisputeStatus.EVIDENCE_REQUESTED, DisputeStatus.RESOLVED_MERCHANT_WIN),
        (DisputeStatus.UNDER_REVIEW, DisputeStatus.OPEN),
        (DisputeStatus.RESOLVED_CUSTOMER_WIN, DisputeStatus.OPEN),
        (DisputeStatus.RESOLVED_CUSTOMER_WIN, DisputeStatus.RESOLVED_MERCHANT_WIN),
        (DisputeStatus.RESOLVED_MERCHANT_WIN, DisputeStatus.RESOLVED_CUSTOMER_WIN),
    ]
    for src, dst in illegal_pairs:
        with pytest.raises(InvalidDisputeTransitionError):
            validate_transition(src, dst)


def test_terminal_states_and_outcome_mapping() -> None:
    assert not is_terminal(DisputeStatus.OPEN)
    assert not is_terminal(DisputeStatus.EVIDENCE_REQUESTED)
    assert not is_terminal(DisputeStatus.UNDER_REVIEW)
    assert is_terminal(DisputeStatus.RESOLVED_CUSTOMER_WIN)
    assert is_terminal(DisputeStatus.RESOLVED_MERCHANT_WIN)

    assert outcome_to_status(DisputeOutcome.CUSTOMER_WIN) == DisputeStatus.RESOLVED_CUSTOMER_WIN
    assert outcome_to_status(DisputeOutcome.MERCHANT_WIN) == DisputeStatus.RESOLVED_MERCHANT_WIN


def test_sla_deadline_and_expiry_checks() -> None:
    opened = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    deadline = compute_sla_deadline(opened, sla_days=15)
    assert deadline == opened + timedelta(days=15)

    assert not is_sla_expired(DisputeStatus.OPEN, deadline, opened + timedelta(days=14))
    assert is_sla_expired(DisputeStatus.OPEN, deadline, opened + timedelta(days=15))
    assert is_sla_expired(
        DisputeStatus.EVIDENCE_REQUESTED, deadline, opened + timedelta(days=16)
    )
    assert not is_sla_expired(DisputeStatus.UNDER_REVIEW, deadline, opened + timedelta(days=20))
    assert not is_sla_expired(
        DisputeStatus.RESOLVED_MERCHANT_WIN, deadline, opened + timedelta(days=20)
    )

    with pytest.raises(DisputeError):
        compute_sla_deadline(opened, sla_days=0)
