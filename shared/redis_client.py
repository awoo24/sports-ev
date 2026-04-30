"""Async Redis client helper."""
from __future__ import annotations

from redis.asyncio import Redis, from_url


async def create_client(url: str) -> Redis:
    """Create and ping an async Redis client."""
    client: Redis = from_url(url, encoding="utf-8", decode_responses=True)
    await client.ping()
    return client


async def close_client(client: Redis) -> None:
    """Close the Redis client."""
    await client.aclose()
