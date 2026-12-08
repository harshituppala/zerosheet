from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.session import create_engine, create_session_factory
from app.ledger.seed import seed_initial_ledger
from app.main import create_app


def _test_database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://ledgerpulse:ledgerpulse@postgres:5432/ledgerpulse",
    )


def _test_redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://redis:6379/0")


@pytest_asyncio.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_engine(_test_database_url())
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    factory = create_session_factory(db_engine)
    async with factory() as session:
        await session.execute(
            text(
                """
                TRUNCATE TABLE
                    fraud_alerts,
                    processed_events,
                    disputes,
                    outbox_events,
                    ledger_entries,
                    ledger_transactions,
                    accounts
                RESTART IDENTITY CASCADE
                """
            )
        )
        await session.commit()
        await seed_initial_ledger(session)
    return factory


@pytest_asyncio.fixture
async def db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def redis_client() -> AsyncIterator[Redis]:
    client = Redis.from_url(_test_redis_url(), decode_responses=True)
    await client.flushdb()
    try:
        yield client
    finally:
        await client.aclose()


@pytest_asyncio.fixture
async def api_client(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: Redis,
) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        database_url=_test_database_url(),
        redis_url=_test_redis_url(),
        log_level="WARNING",
    )
    app = create_app(
        settings=settings,
        session_factory=session_factory,
        redis_client=redis_client,
        run_background_tasks=False,
        seed_on_startup=False,
    )
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
