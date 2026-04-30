"""Persist events + odds and publish change notifications.

For each (event, book, market) tuple returned by the provider:
  * upsert the event row (new events get created; completed flag flips status)
  * compare each outcome's decimal_odds against current_odds
  * insert into odds_snapshots ONLY on change
  * always upsert current_odds
  * publish one Redis message per (event, market, book) that had any change

Redis payload follows the Week 1 spec: {event_id, market_id, book_id}.
Stale current_odds rows are left in place — the detector filters by updated_at.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg
from redis.asyncio import Redis

from ingestion.normalizer import TeamAliasCache, is_known_market
from shared.logging import get_logger
from shared.models import ProviderEvent

log = get_logger(__name__)

REDIS_ODDS_CHANNEL = "odds_updates"
_PROVIDER_NAME = "theoddsapi"


@dataclass(slots=True)
class RefMaps:
    """Lookup caches for sport/book/market IDs."""

    sport_id_by_key: dict[str, int]
    book_id_by_key: dict[str, int]
    market_id_by_key: dict[str, int]

    @classmethod
    async def load(cls, pool: asyncpg.Pool) -> "RefMaps":
        async with pool.acquire() as conn:
            sports = await conn.fetch("SELECT id, key FROM sports")
            books = await conn.fetch("SELECT id, key FROM books")
            markets = await conn.fetch("SELECT id, key FROM markets")
        return cls(
            sport_id_by_key={r["key"]: r["id"] for r in sports},
            book_id_by_key={r["key"]: r["id"] for r in books},
            market_id_by_key={r["key"]: r["id"] for r in markets},
        )


class OddsWriter:
    """Writes a batch of provider events to Postgres and publishes to Redis."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        redis: Redis,
        ref: RefMaps,
        aliases: TeamAliasCache,
        tracked_book_keys: set[str],
    ) -> None:
        self._pool = pool
        self._redis = redis
        self._ref = ref
        self._aliases = aliases
        self._tracked_books = tracked_book_keys

    async def write_events(
        self,
        sport_key: str,
        events: list[ProviderEvent],
    ) -> dict[str, int]:
        """Write all events for one sport. Returns {events, snapshots, changes}."""
        sport_id = self._ref.sport_id_by_key.get(sport_key)
        if sport_id is None:
            log.warning("unknown_sport", sport_key=sport_key)
            return {"events": 0, "snapshots": 0, "changes": 0}

        total_snapshots = 0
        publish_keys: list[tuple[UUID, int, int]] = []
        events_written = 0

        for ev in events:
            try:
                snaps, keys = await self._write_event(sport_id, ev)
            except Exception as exc:  # noqa: BLE001 — log and continue
                log.exception(
                    "event_write_failed",
                    external_id=ev.external_id,
                    error=str(exc),
                )
                continue
            total_snapshots += snaps
            publish_keys.extend(keys)
            events_written += 1

        # Publish after DB work so subscribers always see a consistent DB state.
        for event_id, market_id, book_id in publish_keys:
            payload = json.dumps(
                {
                    "event_id": str(event_id),
                    "market_id": market_id,
                    "book_id": book_id,
                }
            )
            try:
                await self._redis.publish(REDIS_ODDS_CHANNEL, payload)
            except Exception as exc:  # noqa: BLE001
                log.warning("redis_publish_failed", error=str(exc))

        return {
            "events": events_written,
            "snapshots": total_snapshots,
            "changes": len(publish_keys),
        }

    async def _write_event(
        self,
        sport_id: int,
        ev: ProviderEvent,
    ) -> tuple[int, list[tuple[UUID, int, int]]]:
        """Persist one event + its odds. Returns (snapshot_row_count, publish_keys)."""
        now = datetime.now(timezone.utc)

        async with self._pool.acquire() as conn:
            async with conn.transaction():
                # Seed the alias table so Week 2+ normalization has data to work with.
                await self._aliases.canonical(conn, sport_id, ev.home_team)
                await self._aliases.canonical(conn, sport_id, ev.away_team)

                # Upsert event. Only transition status if the provider says completed.
                new_status = "completed" if ev.completed else "upcoming"
                row = await conn.fetchrow(
                    """
                    INSERT INTO events (sport_id, home_team, away_team, commence_time,
                                        external_id, provider, status)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (provider, external_id) DO UPDATE SET
                        commence_time = EXCLUDED.commence_time,
                        status = CASE
                            WHEN EXCLUDED.status = 'completed' THEN 'completed'
                            ELSE events.status
                        END
                    RETURNING id
                    """,
                    sport_id,
                    ev.home_team,
                    ev.away_team,
                    ev.commence_time,
                    ev.external_id,
                    _PROVIDER_NAME,
                    new_status,
                )
                event_id: UUID = row["id"]

                if ev.completed:
                    # Don't record odds for games that are over.
                    return 0, []

                snapshots: list[tuple[Any, ...]] = []
                upserts: list[tuple[Any, ...]] = []
                changed_keys: set[tuple[UUID, int, int]] = set()

                for book in ev.books:
                    if book.book_key not in self._tracked_books:
                        continue
                    book_id = self._ref.book_id_by_key.get(book.book_key)
                    if book_id is None:
                        log.warning("unknown_book", book_key=book.book_key)
                        continue

                    for market in book.markets:
                        if not is_known_market(market.market_key):
                            continue
                        market_id = self._ref.market_id_by_key.get(market.market_key)
                        if market_id is None:
                            continue

                        existing_rows = await conn.fetch(
                            """
                            SELECT outcome_name, outcome_point, decimal_odds
                            FROM current_odds
                            WHERE event_id = $1 AND book_id = $2 AND market_id = $3
                            """,
                            event_id,
                            book_id,
                            market_id,
                        )
                        # Key existing by (name, point-or-0); compare as Decimal.
                        existing: dict[tuple[str, Decimal], Decimal] = {}
                        for r in existing_rows:
                            pt = r["outcome_point"]
                            pt_key = Decimal(pt) if pt is not None else Decimal(0)
                            existing[(r["outcome_name"], pt_key)] = Decimal(r["decimal_odds"])

                        market_changed = False
                        for oc in market.outcomes:
                            pt_key = oc.point if oc.point is not None else Decimal(0)
                            prior = existing.get((oc.name, pt_key))
                            if prior is None or prior != oc.decimal_odds:
                                snapshots.append(
                                    (
                                        event_id,
                                        book_id,
                                        market_id,
                                        oc.name,
                                        oc.point,
                                        oc.decimal_odds,
                                        oc.american_odds,
                                        now,
                                    )
                                )
                                market_changed = True

                            upserts.append(
                                (
                                    event_id,
                                    book_id,
                                    market_id,
                                    oc.name,
                                    oc.point,
                                    oc.decimal_odds,
                                    oc.american_odds,
                                    now,
                                )
                            )

                        if market_changed:
                            changed_keys.add((event_id, market_id, book_id))

                if snapshots:
                    await conn.executemany(
                        """
                        INSERT INTO odds_snapshots
                            (event_id, book_id, market_id, outcome_name,
                             outcome_point, decimal_odds, american_odds, updated_at)
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                        """,
                        snapshots,
                    )

                if upserts:
                    await conn.executemany(
                        """
                        INSERT INTO current_odds
                            (event_id, book_id, market_id, outcome_name,
                             outcome_point, decimal_odds, american_odds, updated_at)
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                        ON CONFLICT (event_id, book_id, market_id, outcome_name,
                                     COALESCE(outcome_point, 0))
                        DO UPDATE SET
                            decimal_odds = EXCLUDED.decimal_odds,
                            american_odds = EXCLUDED.american_odds,
                            updated_at = EXCLUDED.updated_at
                        """,
                        upserts,
                    )

                return len(snapshots), list(changed_keys)
