from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.config import Settings


@dataclass(frozen=True, slots=True)
class BusMessage:
    message_id: str
    event_id: str
    event_type: str
    payload: dict[str, Any]


class EventBus(ABC):
    @abstractmethod
    async def publish(
        self,
        topic: str,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        """Publish an event envelope and return the broker assigned message id."""

    @abstractmethod
    async def ensure_group(self, topic: str, group: str) -> None:
        """Ensure the consumer group exists before reading."""

    @abstractmethod
    async def consume(
        self,
        topic: str,
        group: str,
        consumer: str,
        *,
        count: int = 50,
        block_ms: int = 400,
    ) -> list[BusMessage]:
        """Read a batch of undelivered messages for a consumer group."""

    @abstractmethod
    async def ack(self, topic: str, group: str, message_id: str) -> None:
        """Acknowledge message processing completion."""


class RedisStreamsEventBus(EventBus):
    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client

    async def publish(
        self,
        topic: str,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        fields: dict[str, str] = {
            "event_id": event_id,
            "event_type": event_type,
            "payload": json.dumps(payload, separators=(",", ":")),
        }
        message_id = await self._redis.xadd(topic, fields)  # type: ignore[arg-type]
        return str(message_id)

    async def ensure_group(self, topic: str, group: str) -> None:
        try:
            await self._redis.xgroup_create(topic, group, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def consume(
        self,
        topic: str,
        group: str,
        consumer: str,
        *,
        count: int = 50,
        block_ms: int = 400,
    ) -> list[BusMessage]:
        response = await self._redis.xreadgroup(
            groupname=group,
            consumername=consumer,
            streams={topic: ">"},
            count=count,
            block=block_ms,
        )
        if not response:
            return []

        messages: list[BusMessage] = []
        for _stream_name, entries in response:
            for msg_id, raw_fields in entries:
                parsed_payload = json.loads(raw_fields.get("payload", "{}"))
                messages.append(
                    BusMessage(
                        message_id=str(msg_id),
                        event_id=str(raw_fields.get("event_id", "")),
                        event_type=str(raw_fields.get("event_type", "")),
                        payload=parsed_payload if isinstance(parsed_payload, dict) else {},
                    )
                )
        return messages

    async def ack(self, topic: str, group: str, message_id: str) -> None:
        await self._redis.xack(topic, group, message_id)


class SqsEventBus(EventBus):
    """Amazon SQS adapter implementing the same EventBus contract for AWS deployments."""

    def __init__(self, queue_url: str, region_name: str = "ca-central-1") -> None:
        if not queue_url:
            raise ValueError("SQS_QUEUE_URL must be configured for SqsEventBus")
        import boto3

        self._queue_url = queue_url
        self._client: Any = boto3.client("sqs", region_name=region_name)

    async def publish(
        self,
        topic: str,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        body = json.dumps(
            {
                "topic": topic,
                "event_id": event_id,
                "event_type": event_type,
                "payload": payload,
            },
            separators=(",", ":"),
        )
        response: dict[str, Any] = await asyncio.to_thread(
            self._client.send_message,
            QueueUrl=self._queue_url,
            MessageBody=body,
        )
        return str(response["MessageId"])

    async def ensure_group(self, topic: str, group: str) -> None:
        # SQS queues do not require consumer group registration.
        return None

    async def consume(
        self,
        topic: str,
        group: str,
        consumer: str,
        *,
        count: int = 10,
        block_ms: int = 1000,
    ) -> list[BusMessage]:
        wait_seconds = max(1, min(20, block_ms // 1000))
        max_messages = max(1, min(10, count))
        response: dict[str, Any] = await asyncio.to_thread(
            self._client.receive_message,
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=max_messages,
            WaitTimeSeconds=wait_seconds,
        )
        raw_messages: list[dict[str, Any]] = response.get("Messages", [])
        parsed: list[BusMessage] = []
        for item in raw_messages:
            envelope = json.loads(item.get("Body", "{}"))
            parsed.append(
                BusMessage(
                    message_id=str(item["ReceiptHandle"]),
                    event_id=str(envelope.get("event_id", "")),
                    event_type=str(envelope.get("event_type", "")),
                    payload=envelope.get("payload", {}),
                )
            )
        return parsed

    async def ack(self, topic: str, group: str, message_id: str) -> None:
        await asyncio.to_thread(
            self._client.delete_message,
            QueueUrl=self._queue_url,
            ReceiptHandle=message_id,
        )


def build_event_bus(settings: Settings, redis_client: Redis | None = None) -> EventBus:
    backend = settings.event_bus_backend.lower().strip()
    if backend == "sqs":
        return SqsEventBus(queue_url=settings.sqs_queue_url, region_name=settings.aws_region)
    if redis_client is None:
        raise ValueError("redis_client is required when EVENT_BUS_BACKEND=redis")
    return RedisStreamsEventBus(redis_client)
