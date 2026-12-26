from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

from redis import Redis
from redis.asyncio import Redis as AsyncRedis

from app.config import get_settings


CHANNEL = "aisummit:events"


def publish_event(event_type: str, entity_id: str = "", **extra: Any) -> None:
    payload = {
        "type": event_type,
        "entity_id": entity_id,
        "at": datetime.now(timezone.utc).isoformat(),
        **extra,
    }
    try:
        client = Redis.from_url(get_settings().redis_url, socket_connect_timeout=1)
        client.publish(CHANNEL, json.dumps(payload, ensure_ascii=False))
        client.close()
    except Exception:
        # Polling remains the supported fallback when Redis is unavailable.
        return


async def event_stream() -> AsyncIterator[str]:
    client = AsyncRedis.from_url(get_settings().redis_url, socket_connect_timeout=2)
    pubsub = client.pubsub()
    try:
        await pubsub.subscribe(CHANNEL)
        yield 'event: connected\ndata: {"type":"connected"}\n\n'
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15)
            if message and message.get("data"):
                raw = message["data"]
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                yield f"event: update\ndata: {raw}\n\n"
            else:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.1)
    except asyncio.CancelledError:
        raise
    except Exception:
        while True:
            yield ": redis-unavailable; polling-fallback\n\n"
            await asyncio.sleep(15)
    finally:
        await pubsub.close()
        await client.close()
