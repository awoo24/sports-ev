"""Async Postgres connection pool helpers."""
from __future__ import annotations

import asyncpg


async def create_pool(
    dsn: str,
    min_size: int = 2,
    max_size: int = 10,
    command_timeout: float = 30.0,
) -> asyncpg.Pool:
    """Create an asyncpg connection pool."""
    return await asyncpg.create_pool(
        dsn=dsn,
        min_size=min_size,
        max_size=max_size,
        command_timeout=command_timeout,
    )


async def close_pool(pool: asyncpg.Pool) -> None:
    """Close the pool, waiting for in-flight queries to finish."""
    await pool.close()
