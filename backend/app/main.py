from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict
from typing import Any

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.routes import router
from app.chaos.runner import ChaosController
from app.config import Settings, get_settings
from app.db.session import get_engine, get_session_factory
from app.ledger.seed import seed_initial_ledger
from app.logging_config import configure_logging
from app.telemetry.metrics import RealtimeHub, TelemetryRecorder

logger = structlog.get_logger(__name__)


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


def create_app(
    *,
    settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    redis_client: Redis | None = None,
    run_background_tasks: bool = True,
    seed_on_startup: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    @contextlib.asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns_redis = redis_client is None
        active_redis = redis_client or Redis.from_url(cfg.redis_url, decode_responses=True)
        active_factory = session_factory or get_session_factory()

        telemetry = TelemetryRecorder(redis_client=active_redis)
        hub = RealtimeHub()
        chaos = ChaosController(telemetry=telemetry, realtime_hub=hub)

        application.state.settings = cfg
        application.state.redis = active_redis
        application.state.session_factory = active_factory
        application.state.telemetry = telemetry
        application.state.realtime_hub = hub
        application.state.chaos_controller = chaos

        if seed_on_startup:
            async with active_factory() as session:
                await seed_initial_ledger(session)
            await telemetry.capture_point()

        stop_event = asyncio.Event()
        bg_tasks: list[asyncio.Task[None]] = []

        if run_background_tasks:
            async def pubsub_listener() -> None:
                while not stop_event.is_set():
                    pubsub = active_redis.pubsub()
                    try:
                        await pubsub.subscribe(cfg.realtime_pubsub_channel)
                        while not stop_event.is_set():
                            message = await pubsub.get_message(
                                ignore_subscribe_messages=True, timeout=1.0
                            )
                            if message and isinstance(message.get("data"), str):
                                await hub.broadcast_raw(message["data"])
                    except asyncio.CancelledError:
                        break
                    except Exception as exc:
                        logger.warning("redis_pubsub_error", error=str(exc))
                        await asyncio.sleep(1.0)
                    finally:
                        with contextlib.suppress(Exception):
                            await pubsub.unsubscribe(cfg.realtime_pubsub_channel)
                            await pubsub.aclose()

            async def metrics_ticker() -> None:
                while not stop_event.is_set():
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=2.0)
                    except TimeoutError:
                        point = await telemetry.capture_point()
                        if hub.client_count > 0:
                            await hub.broadcast("metrics_tick", asdict(point))

            bg_tasks.append(asyncio.create_task(pubsub_listener(), name="pubsub_listener"))
            bg_tasks.append(asyncio.create_task(metrics_ticker(), name="metrics_ticker"))

        logger.info("api_started")
        try:
            yield
        finally:
            stop_event.set()
            for task in bg_tasks:
                task.cancel()
            if bg_tasks:
                await asyncio.gather(*bg_tasks, return_exceptions=True)
            if owns_redis:
                await active_redis.aclose()
            if session_factory is None:
                await get_engine().dispose()
            logger.info("api_stopped")

    application = FastAPI(
        title="ZeroSheet Double Entry Ledger",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.add_middleware(RequestIDMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(router)

    @application.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
        r_client: Redis = request.app.state.redis
        async with factory() as session:
            await session.execute(text("SELECT 1"))
        pong = await r_client.ping()
        return {"status": "ok", "postgres": "ok", "redis": "ok" if pong else "degraded"}

    return application


app = create_app()
