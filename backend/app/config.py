from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    zerosheet_env: str = "local"
    database_url: str = "postgresql+asyncpg://zerosheet:zerosheet_dev@postgres:5432/zerosheet"
    redis_url: str = "redis://redis:6379/0"
    event_bus_backend: str = "redis"
    event_stream_name: str = "zerosheet:ledger_events"
    realtime_pubsub_channel: str = "zerosheet:telemetry"
    sqs_queue_url: str = ""
    aws_region: str = "ca-central-1"
    log_level: str = "INFO"
    outbox_poll_interval_seconds: float = 0.2
    fraud_poll_block_ms: int = 400
    sla_check_interval_seconds: float = 30.0
    cors_origins: str = "http://localhost:5174,http://127.0.0.1:5174"
    db_pool_size: int = 20
    db_max_overflow: int = 30

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
