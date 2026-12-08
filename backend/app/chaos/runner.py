from __future__ import annotations

import asyncio
import random
import time
import uuid
from dataclasses import asdict, dataclass

import structlog
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account
from app.ledger.invariants import verify_ledger_invariants
from app.ledger.seed import CLEARING_ACCOUNT_CODE, ESCROW_ACCOUNT_CODE
from app.ledger.service import LedgerService
from app.ledger.types import TransactionType, TransferRequest
from app.telemetry.metrics import RealtimeHub, TelemetryRecorder, compute_percentile

logger = structlog.get_logger(__name__)


@dataclass(slots=True)
class ChaosConfig:
    duplicate_rate: float = 0.0
    injected_latency_ms: int = 0
    enable_fraud_burst: bool = False


@dataclass(frozen=True, slots=True)
class ChaosBurstSummary:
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


class ChaosController:
    def __init__(
        self,
        telemetry: TelemetryRecorder,
        realtime_hub: RealtimeHub,
        ledger_service: LedgerService | None = None,
    ) -> None:
        self._config = ChaosConfig()
        self._telemetry = telemetry
        self._hub = realtime_hub
        self._ledger = ledger_service or LedgerService()
        self._burst_lock = asyncio.Lock()

    def get_config(self) -> ChaosConfig:
        return ChaosConfig(
            duplicate_rate=self._config.duplicate_rate,
            injected_latency_ms=self._config.injected_latency_ms,
            enable_fraud_burst=self._config.enable_fraud_burst,
        )

    def update_config(
        self,
        *,
        duplicate_rate: float | None = None,
        injected_latency_ms: int | None = None,
        enable_fraud_burst: bool | None = None,
    ) -> ChaosConfig:
        if duplicate_rate is not None:
            self._config.duplicate_rate = max(0.0, min(0.5, float(duplicate_rate)))
        if injected_latency_ms is not None:
            self._config.injected_latency_ms = max(0, min(800, int(injected_latency_ms)))
        if enable_fraud_burst is not None:
            self._config.enable_fraud_burst = bool(enable_fraud_burst)
        return self.get_config()

    async def run_burst(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        total_transfers: int = 120,
        concurrency: int = 24,
    ) -> ChaosBurstSummary:
        async with self._burst_lock:
            cfg = self.get_config()
            async with session_factory() as setup_session:
                accounts = list(
                    (
                        await setup_session.scalars(
                            select(Account).where(
                                Account.code.notin_([CLEARING_ACCOUNT_CODE, ESCROW_ACCOUNT_CODE])
                            )
                        )
                    ).all()
                )
            if len(accounts) < 2:
                raise ValueError("at least two operational accounts are required for a burst")

            customers = [a for a in accounts if a.code.startswith("customer:")]
            merchants = [a for a in accounts if a.code.startswith("merchant:")]
            if not customers or not merchants:
                customers = accounts[: len(accounts) // 2]
                merchants = accounts[len(accounts) // 2 :]

            rng = random.Random()
            run_id = uuid.uuid4().hex[:10]
            requests: list[TransferRequest] = []
            fraud_burst_count = 0

            if cfg.enable_fraud_burst:
                fraud_customer = customers[0]
                fraud_merchant = merchants[0]
                small_amounts = [250, 250, 250, 250, 199, 325, 450, 150, 299, 410]
                for idx, amt in enumerate(small_amounts):
                    requests.append(
                        TransferRequest(
                            idempotency_key=f"chaos:{run_id}:fraud:{idx}",
                            source_account_id=fraud_customer.id,
                            destination_account_id=fraud_merchant.id,
                            amount_cents=amt,
                            currency="CAD",
                            tx_type=TransactionType.TRANSFER,
                            reference=f"Card probe #{run_id}-{idx}",
                        )
                    )
                fraud_burst_count = len(small_amounts)

            base_unique_target = max(10, total_transfers - fraud_burst_count)
            duplicate_count = int(round(base_unique_target * cfg.duplicate_rate))
            unique_count = max(1, base_unique_target - duplicate_count)

            unique_requests: list[TransferRequest] = []
            for idx in range(unique_count):
                # Alternate A->B and B->A across customer and merchant pairs to stress row locking.
                cust = customers[idx % len(customers)]
                merch = merchants[(idx // len(customers)) % len(merchants)]
                if idx % 2 == 0:
                    src, dst = cust.id, merch.id
                else:
                    src, dst = merch.id, cust.id
                amount = rng.randint(650, 4_500)
                unique_requests.append(
                    TransferRequest(
                        idempotency_key=f"chaos:{run_id}:tx:{idx}",
                        source_account_id=src,
                        destination_account_id=dst,
                        amount_cents=amount,
                        currency="CAD",
                        tx_type=TransactionType.TRANSFER,
                        reference=f"Burst transfer #{run_id}-{idx}",
                    )
                )

            requests.extend(unique_requests)
            for _ in range(duplicate_count):
                replay_target = rng.choice(unique_requests)
                requests.append(replay_target)
            rng.shuffle(requests)

            latencies_ms: list[float] = []
            unique_posted = 0
            burst_duplicate_blocks = 0
            failed_count = 0
            deadlocks = 0
            completed = 0
            total_attempts = len(requests)
            semaphore = asyncio.Semaphore(max(1, min(64, concurrency)))
            stats_lock = asyncio.Lock()

            start_mono = time.perf_counter()

            async def execute_one(req: TransferRequest) -> None:
                nonlocal unique_posted, burst_duplicate_blocks, failed_count, deadlocks, completed
                async with semaphore:
                    t0 = time.perf_counter()
                    if cfg.injected_latency_ms > 0:
                        jitter_ms = rng.uniform(
                            cfg.injected_latency_ms * 0.4, cfg.injected_latency_ms
                        )
                        await asyncio.sleep(jitter_ms / 1000.0)

                    replayed = False
                    failed = False
                    is_deadlock = False
                    try:
                        async with session_factory() as session:
                            result = await self._ledger.post_transfer(session, req)
                            replayed = result.replayed
                    except DBAPIError as exc:
                        failed = True
                        if "deadlock" in str(exc).lower():
                            is_deadlock = True
                        logger.warning("chaos_transfer_db_error", error=str(exc))
                    except Exception as exc:
                        failed = True
                        logger.warning("chaos_transfer_error", error=str(exc))

                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    await self._telemetry.record_transfer(
                        elapsed_ms, replayed=replayed, failed=failed
                    )

                    should_emit = False
                    async with stats_lock:
                        latencies_ms.append(elapsed_ms)
                        completed += 1
                        if failed:
                            failed_count += 1
                            if is_deadlock:
                                deadlocks += 1
                        elif replayed:
                            burst_duplicate_blocks += 1
                        else:
                            unique_posted += 1
                        if completed % 15 == 0 or completed == total_attempts:
                            should_emit = True
                        progress_snapshot = {
                            "completed": completed,
                            "total": total_attempts,
                            "unique_posted": unique_posted,
                            "duplicate_blocks": burst_duplicate_blocks,
                            "deadlocks": deadlocks,
                        }

                    if should_emit:
                        point = await self._telemetry.capture_point()
                        await self._hub.broadcast("metrics_tick", asdict(point))
                        await self._hub.broadcast("burst_progress", progress_snapshot)

            await asyncio.gather(*(execute_one(req) for req in requests))
            total_duration_ms = (time.perf_counter() - start_mono) * 1000.0
            throughput_tps = round(
                total_attempts / max(0.001, total_duration_ms / 1000.0), 1
            )

            total_dup_blocks = await self._telemetry.get_duplicate_blocks()
            async with session_factory() as verify_session:
                report = await verify_ledger_invariants(
                    verify_session, duplicate_blocks=total_dup_blocks
                )

            summary = ChaosBurstSummary(
                total_attempts=total_attempts,
                unique_posted=unique_posted,
                duplicate_blocks=burst_duplicate_blocks,
                failed_count=failed_count,
                deadlocks=deadlocks,
                fraud_burst_transfers=fraud_burst_count,
                duration_ms=round(total_duration_ms, 2),
                throughput_tps=throughput_tps,
                p50_ms=compute_percentile(latencies_ms, 50.0),
                p95_ms=compute_percentile(latencies_ms, 95.0),
                p99_ms=compute_percentile(latencies_ms, 99.0),
                drift_cents=report.drift_cents,
                invariants_verified=report.verified,
                total_duplicate_blocks=total_dup_blocks,
            )

            await self._hub.broadcast("invariants_update", asdict(report))
            await self._hub.broadcast("burst_complete", asdict(summary))
            logger.info("chaos_burst_completed", **asdict(summary))
            return summary
