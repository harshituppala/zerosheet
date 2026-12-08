from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.disputes.machine import DisputeOutcome, DisputeStatus


class AccountResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    account_type: str
    currency: str
    balance_cents: int
    allow_negative: bool
    version: int
    created_at: datetime
    updated_at: datetime


class LedgerEntryResponse(BaseModel):
    id: uuid.UUID
    transaction_id: uuid.UUID
    account_id: uuid.UUID
    direction: str
    amount_cents: int
    currency: str
    balance_after_cents: int
    created_at: datetime


class LinkedLedgerEntryResponse(LedgerEntryResponse):
    tx_type: str
    account_name: str


class CreateTransferRequest(BaseModel):
    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID
    amount_cents: int = Field(gt=0)
    currency: str = Field(default="CAD", min_length=3, max_length=3)
    reference: str = Field(default="", max_length=255)


class TransferResponse(BaseModel):
    transaction_id: uuid.UUID
    idempotency_key: str
    tx_type: str
    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID
    amount_cents: int
    currency: str
    reference: str
    status: str
    created_at: datetime
    replayed: bool
    entries: list[LedgerEntryResponse]


class TransactionSummaryResponse(BaseModel):
    id: uuid.UUID
    idempotency_key: str
    tx_type: str
    source_account_id: uuid.UUID
    source_account_name: str
    destination_account_id: uuid.UUID
    destination_account_name: str
    amount_cents: int
    currency: str
    reference: str
    status: str
    created_at: datetime
    dispute_id: uuid.UUID | None = None


class InvariantsResponse(BaseModel):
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
    duplicate_blocks: int


class OpenDisputeRequest(BaseModel):
    original_transaction_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=255)
    sla_days: int = Field(default=15, ge=1, le=90)


class DisputeVersionRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)


class SubmitEvidenceRequest(BaseModel):
    evidence_summary: str = Field(min_length=3, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)


class ResolveDisputeRequest(BaseModel):
    outcome: DisputeOutcome
    resolution_note: str = Field(default="", max_length=500)
    expected_version: int | None = Field(default=None, ge=1)


class DisputeResponse(BaseModel):
    id: uuid.UUID
    original_transaction_id: uuid.UUID
    customer_account_id: uuid.UUID
    customer_name: str
    merchant_account_id: uuid.UUID
    merchant_name: str
    amount_cents: int
    currency: str
    reason: str
    status: DisputeStatus
    evidence_summary: str | None
    resolution_note: str | None
    hold_transaction_id: uuid.UUID
    resolution_transaction_id: uuid.UUID | None
    version: int
    sla_deadline_at: datetime
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    ledger_entries: list[LinkedLedgerEntryResponse]


class FraudAlertResponse(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_name: str
    transaction_id: uuid.UUID
    rule_code: str
    severity: str
    details: dict[str, Any]
    created_at: datetime


class ChaosConfigRequest(BaseModel):
    duplicate_rate: float | None = Field(default=None, ge=0.0, le=0.5)
    injected_latency_ms: int | None = Field(default=None, ge=0, le=800)
    enable_fraud_burst: bool | None = None


class ChaosConfigResponse(BaseModel):
    duplicate_rate: float
    injected_latency_ms: int
    enable_fraud_burst: bool


class ChaosBurstRequest(BaseModel):
    total_transfers: int = Field(default=120, ge=10, le=500)
    concurrency: int = Field(default=24, ge=1, le=64)


class ChaosBurstResponse(BaseModel):
    total_attempts: int
    unique_posted: int
    duplicate_blocks: int
    failed_count: int
    deadlocks: int
    fraud_burst_transfers: int
    duration_ms: float
    throughput_tps: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    drift_cents: int
    invariants_verified: bool
    total_duplicate_blocks: int
