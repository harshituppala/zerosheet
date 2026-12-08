from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import asdict
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.schemas import (
    AccountResponse,
    ChaosBurstRequest,
    ChaosBurstResponse,
    ChaosConfigRequest,
    ChaosConfigResponse,
    CreateTransferRequest,
    DisputeResponse,
    DisputeVersionRequest,
    FraudAlertResponse,
    InvariantsResponse,
    LedgerEntryResponse,
    LinkedLedgerEntryResponse,
    OpenDisputeRequest,
    ResolveDisputeRequest,
    SubmitEvidenceRequest,
    TransactionSummaryResponse,
    TransferResponse,
)
from app.chaos.runner import ChaosController
from app.db.models import Account, Dispute, FraudAlert, LedgerTransaction
from app.disputes.machine import (
    DisputeError,
    DisputeNotFoundError,
    DuplicateDisputeError,
    InvalidDisputeTransitionError,
    OptimisticLockError,
)
from app.disputes.service import DisputeDetail, DisputeService
from app.ledger.invariants import verify_ledger_invariants
from app.ledger.service import LedgerService
from app.ledger.types import (
    AccountNotFoundError,
    IdempotencyConflictError,
    InsufficientFundsError,
    InvalidTransferError,
    TransactionType,
    TransferRequest,
)
from app.telemetry.metrics import RealtimeHub, TelemetryRecorder

router = APIRouter()


async def get_session(request: Request) -> Any:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_telemetry(request: Request) -> TelemetryRecorder:
    telemetry: TelemetryRecorder = request.app.state.telemetry
    return telemetry


def get_realtime_hub(request: Request) -> RealtimeHub:
    hub: RealtimeHub = request.app.state.realtime_hub
    return hub


def get_chaos(request: Request) -> ChaosController:
    chaos: ChaosController = request.app.state.chaos_controller
    return chaos


def _serialize_dispute(detail: DisputeDetail) -> DisputeResponse:
    return DisputeResponse(
        id=detail.id,
        original_transaction_id=detail.original_transaction_id,
        customer_account_id=detail.customer_account_id,
        customer_name=detail.customer_name,
        merchant_account_id=detail.merchant_account_id,
        merchant_name=detail.merchant_name,
        amount_cents=detail.amount_cents,
        currency=detail.currency,
        reason=detail.reason,
        status=detail.status,
        evidence_summary=detail.evidence_summary,
        resolution_note=detail.resolution_note,
        hold_transaction_id=detail.hold_transaction_id,
        resolution_transaction_id=detail.resolution_transaction_id,
        version=detail.version,
        sla_deadline_at=detail.sla_deadline_at,
        created_at=detail.created_at,
        updated_at=detail.updated_at,
        resolved_at=detail.resolved_at,
        ledger_entries=[
            LinkedLedgerEntryResponse(
                id=entry.id,
                transaction_id=entry.transaction_id,
                tx_type=entry.tx_type,
                account_id=entry.account_id,
                account_name=entry.account_name,
                direction=str(entry.direction),
                amount_cents=entry.amount_cents,
                currency=entry.currency,
                balance_after_cents=entry.balance_after_cents,
                created_at=entry.created_at,
            )
            for entry in detail.ledger_entries
        ],
    )


@router.get("/api/v1/accounts", response_model=list[AccountResponse])
async def list_accounts(session: AsyncSession = Depends(get_session)) -> list[AccountResponse]:
    rows = (
        await session.scalars(
            select(Account).order_by(Account.account_type.asc(), Account.name.asc())
        )
    ).all()
    return [
        AccountResponse(
            id=row.id,
            code=row.code,
            name=row.name,
            account_type=row.account_type,
            currency=row.currency,
            balance_cents=row.balance_cents,
            allow_negative=row.allow_negative,
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    ]


@router.get("/api/v1/transactions", response_model=list[TransactionSummaryResponse])
async def list_transactions(
    limit: int = Query(default=40, ge=1, le=200),
    tx_type: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> list[TransactionSummaryResponse]:
    stmt = select(LedgerTransaction).order_by(LedgerTransaction.created_at.desc()).limit(limit)
    if tx_type is not None:
        stmt = stmt.where(LedgerTransaction.tx_type == tx_type)
    tx_rows = list((await session.scalars(stmt)).all())
    if not tx_rows:
        return []

    account_ids = {tx.source_account_id for tx in tx_rows} | {
        tx.destination_account_id for tx in tx_rows
    }
    tx_ids = [tx.id for tx in tx_rows]

    accounts = (await session.scalars(select(Account).where(Account.id.in_(account_ids)))).all()
    names = {acct.id: acct.name for acct in accounts}

    disputes = (
        await session.scalars(
            select(Dispute).where(Dispute.original_transaction_id.in_(tx_ids))
        )
    ).all()
    dispute_by_tx = {d.original_transaction_id: d.id for d in disputes}

    return [
        TransactionSummaryResponse(
            id=tx.id,
            idempotency_key=tx.idempotency_key,
            tx_type=tx.tx_type,
            source_account_id=tx.source_account_id,
            source_account_name=names.get(tx.source_account_id, str(tx.source_account_id)),
            destination_account_id=tx.destination_account_id,
            destination_account_name=names.get(
                tx.destination_account_id, str(tx.destination_account_id)
            ),
            amount_cents=tx.amount_cents,
            currency=tx.currency,
            reference=tx.reference,
            status=tx.status,
            created_at=tx.created_at,
            dispute_id=dispute_by_tx.get(tx.id),
        )
        for tx in tx_rows
    ]


@router.post("/api/v1/transfers", response_model=TransferResponse)
async def create_transfer(
    payload: CreateTransferRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = Depends(get_session),
    telemetry: TelemetryRecorder = Depends(get_telemetry),
    hub: RealtimeHub = Depends(get_realtime_hub),
    chaos: ChaosController = Depends(get_chaos),
) -> TransferResponse:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )

    t0 = time.perf_counter()
    cfg = chaos.get_config()
    if cfg.injected_latency_ms > 0:
        await asyncio.sleep(cfg.injected_latency_ms / 1000.0)

    service = LedgerService()
    try:
        result = await service.post_transfer(
            session,
            TransferRequest(
                idempotency_key=idempotency_key.strip(),
                source_account_id=payload.source_account_id,
                destination_account_id=payload.destination_account_id,
                amount_cents=payload.amount_cents,
                currency=payload.currency,
                tx_type=TransactionType.TRANSFER,
                reference=payload.reference,
            ),
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InsufficientFundsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except InvalidTransferError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    await telemetry.record_transfer(elapsed_ms, replayed=result.replayed)
    response.status_code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED

    if hub.client_count > 0:
        dup_blocks = await telemetry.get_duplicate_blocks()
        report = await verify_ledger_invariants(session, duplicate_blocks=dup_blocks)
        await hub.broadcast("invariants_update", asdict(report))

    return TransferResponse(
        transaction_id=result.transaction_id,
        idempotency_key=result.idempotency_key,
        tx_type=str(result.tx_type),
        source_account_id=result.source_account_id,
        destination_account_id=result.destination_account_id,
        amount_cents=result.amount_cents,
        currency=result.currency,
        reference=result.reference,
        status=result.status,
        created_at=result.created_at,
        replayed=result.replayed,
        entries=[
            LedgerEntryResponse(
                id=e.id,
                transaction_id=e.transaction_id,
                account_id=e.account_id,
                direction=str(e.direction),
                amount_cents=e.amount_cents,
                currency=e.currency,
                balance_after_cents=e.balance_after_cents,
                created_at=e.created_at,
            )
            for e in result.entries
        ],
    )


@router.get("/api/v1/ledger/invariants", response_model=InvariantsResponse)
async def get_ledger_invariants(
    session: AsyncSession = Depends(get_session),
    telemetry: TelemetryRecorder = Depends(get_telemetry),
) -> InvariantsResponse:
    dup_blocks = await telemetry.get_duplicate_blocks()
    report = await verify_ledger_invariants(session, duplicate_blocks=dup_blocks)
    return InvariantsResponse(**asdict(report))


@router.get("/api/v1/disputes", response_model=list[DisputeResponse])
async def list_disputes(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[DisputeResponse]:
    service = DisputeService()
    disputes = await service.list_disputes(session, limit=limit)
    return [_serialize_dispute(d) for d in disputes]


@router.get("/api/v1/disputes/{dispute_id}", response_model=DisputeResponse)
async def get_dispute(
    dispute_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> DisputeResponse:
    service = DisputeService()
    try:
        detail = await service.get_dispute(session, dispute_id)
    except DisputeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _serialize_dispute(detail)


@router.post(
    "/api/v1/disputes",
    response_model=DisputeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def open_dispute(
    payload: OpenDisputeRequest,
    session: AsyncSession = Depends(get_session),
    telemetry: TelemetryRecorder = Depends(get_telemetry),
    hub: RealtimeHub = Depends(get_realtime_hub),
) -> DisputeResponse:
    service = DisputeService()
    try:
        detail = await service.open_dispute(
            session,
            original_transaction_id=payload.original_transaction_id,
            reason=payload.reason,
            sla_days=payload.sla_days,
        )
    except DisputeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DuplicateDisputeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except InsufficientFundsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except DisputeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    serialized = _serialize_dispute(detail)
    if hub.client_count > 0:
        dup_blocks = await telemetry.get_duplicate_blocks()
        report = await verify_ledger_invariants(session, duplicate_blocks=dup_blocks)
        await hub.broadcast("invariants_update", asdict(report))
        await hub.broadcast("dispute_update", serialized.model_dump(mode="json"))
    return serialized


@router.post("/api/v1/disputes/{dispute_id}/request-evidence", response_model=DisputeResponse)
async def request_dispute_evidence(
    dispute_id: uuid.UUID,
    payload: DisputeVersionRequest | None = None,
    session: AsyncSession = Depends(get_session),
    hub: RealtimeHub = Depends(get_realtime_hub),
) -> DisputeResponse:
    service = DisputeService()
    expected_version = payload.expected_version if payload is not None else None
    try:
        detail = await service.request_evidence(
            session, dispute_id, expected_version=expected_version
        )
    except DisputeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (InvalidDisputeTransitionError, OptimisticLockError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    serialized = _serialize_dispute(detail)
    if hub.client_count > 0:
        await hub.broadcast("dispute_update", serialized.model_dump(mode="json"))
    return serialized


@router.post("/api/v1/disputes/{dispute_id}/submit-evidence", response_model=DisputeResponse)
async def submit_dispute_evidence(
    dispute_id: uuid.UUID,
    payload: SubmitEvidenceRequest,
    session: AsyncSession = Depends(get_session),
    hub: RealtimeHub = Depends(get_realtime_hub),
) -> DisputeResponse:
    service = DisputeService()
    try:
        detail = await service.submit_evidence(
            session,
            dispute_id,
            evidence_summary=payload.evidence_summary,
            expected_version=payload.expected_version,
        )
    except DisputeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (InvalidDisputeTransitionError, OptimisticLockError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except DisputeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    serialized = _serialize_dispute(detail)
    if hub.client_count > 0:
        await hub.broadcast("dispute_update", serialized.model_dump(mode="json"))
    return serialized


@router.post("/api/v1/disputes/{dispute_id}/resolve", response_model=DisputeResponse)
async def resolve_dispute(
    dispute_id: uuid.UUID,
    payload: ResolveDisputeRequest,
    session: AsyncSession = Depends(get_session),
    telemetry: TelemetryRecorder = Depends(get_telemetry),
    hub: RealtimeHub = Depends(get_realtime_hub),
) -> DisputeResponse:
    service = DisputeService()
    try:
        detail = await service.resolve_dispute(
            session,
            dispute_id,
            outcome=payload.outcome,
            resolution_note=payload.resolution_note,
            expected_version=payload.expected_version,
        )
    except DisputeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (InvalidDisputeTransitionError, OptimisticLockError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except DisputeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    serialized = _serialize_dispute(detail)
    if hub.client_count > 0:
        dup_blocks = await telemetry.get_duplicate_blocks()
        report = await verify_ledger_invariants(session, duplicate_blocks=dup_blocks)
        await hub.broadcast("invariants_update", asdict(report))
        await hub.broadcast("dispute_update", serialized.model_dump(mode="json"))
    return serialized


@router.get("/api/v1/fraud/alerts", response_model=list[FraudAlertResponse])
async def list_fraud_alerts(
    limit: int = Query(default=40, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[FraudAlertResponse]:
    rows = list(
        (
            await session.scalars(
                select(FraudAlert).order_by(FraudAlert.created_at.desc()).limit(limit)
            )
        ).all()
    )
    if not rows:
        return []
    account_ids = {r.account_id for r in rows}
    accounts = (await session.scalars(select(Account).where(Account.id.in_(account_ids)))).all()
    names = {acct.id: acct.name for acct in accounts}

    return [
        FraudAlertResponse(
            id=row.id,
            account_id=row.account_id,
            account_name=names.get(row.account_id, str(row.account_id)),
            transaction_id=row.transaction_id,
            rule_code=row.rule_code,
            severity=row.severity,
            details=row.details,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.get("/api/v1/chaos/config", response_model=ChaosConfigResponse)
async def get_chaos_config(
    chaos: ChaosController = Depends(get_chaos),
) -> ChaosConfigResponse:
    cfg = chaos.get_config()
    return ChaosConfigResponse(
        duplicate_rate=cfg.duplicate_rate,
        injected_latency_ms=cfg.injected_latency_ms,
        enable_fraud_burst=cfg.enable_fraud_burst,
    )


@router.post("/api/v1/chaos/config", response_model=ChaosConfigResponse)
async def update_chaos_config(
    payload: ChaosConfigRequest,
    chaos: ChaosController = Depends(get_chaos),
    hub: RealtimeHub = Depends(get_realtime_hub),
) -> ChaosConfigResponse:
    cfg = chaos.update_config(
        duplicate_rate=payload.duplicate_rate,
        injected_latency_ms=payload.injected_latency_ms,
        enable_fraud_burst=payload.enable_fraud_burst,
    )
    response_body = ChaosConfigResponse(
        duplicate_rate=cfg.duplicate_rate,
        injected_latency_ms=cfg.injected_latency_ms,
        enable_fraud_burst=cfg.enable_fraud_burst,
    )
    if hub.client_count > 0:
        await hub.broadcast("chaos_config", response_body.model_dump())
    return response_body


@router.post("/api/v1/chaos/burst", response_model=ChaosBurstResponse)
async def trigger_chaos_burst(
    payload: ChaosBurstRequest,
    request: Request,
    chaos: ChaosController = Depends(get_chaos),
) -> ChaosBurstResponse:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    summary = await chaos.run_burst(
        factory,
        total_transfers=payload.total_transfers,
        concurrency=payload.concurrency,
    )
    return ChaosBurstResponse(**asdict(summary))


@router.get("/api/v1/telemetry/history")
async def get_telemetry_history(
    telemetry: TelemetryRecorder = Depends(get_telemetry),
) -> dict[str, Any]:
    return {"points": telemetry.history()}


@router.websocket("/ws/metrics")
async def metrics_websocket(websocket: WebSocket) -> None:
    hub: RealtimeHub = websocket.app.state.realtime_hub
    telemetry: TelemetryRecorder = websocket.app.state.telemetry
    chaos: ChaosController = websocket.app.state.chaos_controller
    factory: async_sessionmaker[AsyncSession] = websocket.app.state.session_factory

    await hub.connect(websocket)
    try:
        dup_blocks = await telemetry.get_duplicate_blocks()
        async with factory() as session:
            report = await verify_ledger_invariants(session, duplicate_blocks=dup_blocks)
        cfg = chaos.get_config()
        await websocket.send_text(
            json.dumps(
                {
                    "type": "initial_state",
                    "data": {
                        "invariants": asdict(report),
                        "telemetry_history": telemetry.history(),
                        "chaos_config": {
                            "duplicate_rate": cfg.duplicate_rate,
                            "injected_latency_ms": cfg.injected_latency_ms,
                            "enable_fraud_burst": cfg.enable_fraud_burst,
                        },
                    },
                },
                separators=(",", ":"),
            )
        )
        while True:
            _ = await websocket.receive_text()
    except WebSocketDisconnect:
        await hub.disconnect(websocket)
    except Exception:
        await hub.disconnect(websocket)
