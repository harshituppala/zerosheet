from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum


class DisputeStatus(StrEnum):
    OPEN = "OPEN"
    EVIDENCE_REQUESTED = "EVIDENCE_REQUESTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    RESOLVED_CUSTOMER_WIN = "RESOLVED_CUSTOMER_WIN"
    RESOLVED_MERCHANT_WIN = "RESOLVED_MERCHANT_WIN"


class DisputeOutcome(StrEnum):
    CUSTOMER_WIN = "CUSTOMER_WIN"
    MERCHANT_WIN = "MERCHANT_WIN"


ALLOWED_TRANSITIONS: dict[DisputeStatus, frozenset[DisputeStatus]] = {
    DisputeStatus.OPEN: frozenset(
        {
            DisputeStatus.EVIDENCE_REQUESTED,
            DisputeStatus.RESOLVED_CUSTOMER_WIN,
            DisputeStatus.RESOLVED_MERCHANT_WIN,
        }
    ),
    DisputeStatus.EVIDENCE_REQUESTED: frozenset(
        {
            DisputeStatus.UNDER_REVIEW,
            DisputeStatus.RESOLVED_CUSTOMER_WIN,
        }
    ),
    DisputeStatus.UNDER_REVIEW: frozenset(
        {
            DisputeStatus.RESOLVED_CUSTOMER_WIN,
            DisputeStatus.RESOLVED_MERCHANT_WIN,
        }
    ),
    DisputeStatus.RESOLVED_CUSTOMER_WIN: frozenset(),
    DisputeStatus.RESOLVED_MERCHANT_WIN: frozenset(),
}

SLA_EXPIRABLE_STATUSES: frozenset[DisputeStatus] = frozenset(
    {DisputeStatus.OPEN, DisputeStatus.EVIDENCE_REQUESTED}
)

DEFAULT_SLA_DAYS = 15


class DisputeError(Exception):
    """Base error for dispute lifecycle violations."""


class DisputeNotFoundError(DisputeError):
    """Raised when a dispute or source transaction cannot be found."""


class DuplicateDisputeError(DisputeError):
    """Raised when a transaction already has an associated dispute."""


class InvalidDisputeTransitionError(DisputeError):
    """Raised when a dispute state transition is illegal."""


class OptimisticLockError(DisputeError):
    """Raised when an expected dispute version does not match the current row version."""


def is_terminal(status: DisputeStatus) -> bool:
    return len(ALLOWED_TRANSITIONS[status]) == 0


def validate_transition(current: DisputeStatus, target: DisputeStatus) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidDisputeTransitionError(
            f"illegal dispute transition: {current.value} -> {target.value}"
        )


def outcome_to_status(outcome: DisputeOutcome) -> DisputeStatus:
    if outcome == DisputeOutcome.CUSTOMER_WIN:
        return DisputeStatus.RESOLVED_CUSTOMER_WIN
    return DisputeStatus.RESOLVED_MERCHANT_WIN


def compute_sla_deadline(opened_at: datetime, sla_days: int = DEFAULT_SLA_DAYS) -> datetime:
    if sla_days <= 0:
        raise DisputeError("sla_days must be positive")
    return opened_at + timedelta(days=sla_days)


def is_sla_expired(status: DisputeStatus, sla_deadline_at: datetime, now: datetime) -> bool:
    return status in SLA_EXPIRABLE_STATUSES and now >= sla_deadline_at
