from __future__ import annotations

import asyncio
import json
import math
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import WebSocket
from redis.asyncio import Redis

logger = structlog.get_logger(__name__)

DUPLICATE_BLOCKS_REDIS_KEY = "ledgerpulse:metrics:duplicate_blocks"


def compute_percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (pct / 100.0) * (len(ordered) - 1)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return round(ordered[lower], 2)
    weight = rank - lower
    interpolated = ordered[lower] * (1.0 - weight) + ordered[upper] * weight
    return round(interpolated, 2)


@dataclass(frozen=True, slots=True)
class TelemetryPoint:
    timestamp: str
    p50_ms: float
    p95_ms: float
    p99_ms: float
    throughput_tps: float
    duplicate_blocks: int
    sample_count: int


class TelemetryRecorder:
    def __init__(self, redis_client: Redis | None = None, max_samples: int = 1000) -> None:
        self._redis = redis_client
        self._latencies: deque[tuple[float, float]] = deque(maxlen=max_samples)
        self._recent_completions: deque[float] = deque(maxlen=5000)
        self._history: deque[TelemetryPoint] = deque(maxlen=60)
        self._local_duplicate_blocks: int = 0
        self._total_requests: int = 0
        self._error_count: int = 0

    async def record_transfer(
        self,
        latency_ms: float,
        *,
        replayed: bool = False,
        failed: bool = False,
    ) -> None:
        now_mono = time.monotonic()
        self._total_requests += 1
        self._latencies.append((now_mono, latency_ms))
        self._recent_completions.append(now_mono)
        if failed:
            self._error_count += 1
        if replayed:
            await self.increment_duplicate_blocks(1)

    async def increment_duplicate_blocks(self, delta: int = 1) -> int:
        self._local_duplicate_blocks += delta
        if self._redis is not None:
            try:
                value = await self._redis.incrby(DUPLICATE_BLOCKS_REDIS_KEY, delta)
                self._local_duplicate_blocks = int(value)
                return self._local_duplicate_blocks
            except Exception as exc:
                logger.warning("redis_metric_incr_failed", error=str(exc))
        return self._local_duplicate_blocks

    async def get_duplicate_blocks(self) -> int:
        if self._redis is not None:
            try:
                raw = await self._redis.get(DUPLICATE_BLOCKS_REDIS_KEY)
                if raw is not None:
                    self._local_duplicate_blocks = int(raw)
                    return self._local_duplicate_blocks
            except Exception as exc:
                logger.warning("redis_metric_get_failed", error=str(exc))
        return self._local_duplicate_blocks

    async def capture_point(self, *, window_seconds: float = 5.0) -> TelemetryPoint:
        now_mono = time.monotonic()
        cutoff = now_mono - window_seconds
        recent_latencies = [val for ts, val in self._latencies if ts >= cutoff]
        if not recent_latencies:
            # Keep the last 100 samples for percentile continuity after a burst settles.
            recent_latencies = [val for _ts, val in list(self._latencies)[-100:]]

        recent_count = sum(1 for ts in self._recent_completions if ts >= cutoff)
        tps = round(recent_count / window_seconds, 1)
        dup_blocks = await self.get_duplicate_blocks()

        point = TelemetryPoint(
            timestamp=datetime.now(UTC).isoformat(),
            p50_ms=compute_percentile(recent_latencies, 50.0),
            p95_ms=compute_percentile(recent_latencies, 95.0),
            p99_ms=compute_percentile(recent_latencies, 99.0),
            throughput_tps=tps,
            duplicate_blocks=dup_blocks,
            sample_count=len(recent_latencies),
        )
        self._history.append(point)
        return point

    def history(self) -> list[dict[str, Any]]:
        return [asdict(pt) for pt in self._history]


class RealtimeHub:
    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    @property
    def client_count(self) -> int:
        return len(self._connections)

    async def broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        if not self._connections:
            return
        payload = json.dumps({"type": event_type, "data": data}, separators=(",", ":"))
        await self.broadcast_raw(payload)

    async def broadcast_raw(self, raw_json: str) -> None:
        async with self._lock:
            targets = list(self._connections)
        if not targets:
            return

        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(raw_json)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._connections.discard(ws)
