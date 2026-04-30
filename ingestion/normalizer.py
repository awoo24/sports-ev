"""Team-name and market-key normalization.

Team normalization is scoped per sport. Unknown aliases are auto-inserted
into team_aliases with canonical_name = alias and a warning is logged so
you can manually dedupe canonicals later.
"""
from __future__ import annotations

import asyncpg

from shared.logging import get_logger

log = get_logger(__name__)


# The Odds API market keys we know how to persist. Unknown markets are skipped.
_KNOWN_MARKET_KEYS: frozenset[str] = frozenset({"h2h", "spreads", "totals", "h2h_3_way"})


def is_known_market(market_key: str) -> bool:
    return market_key in _KNOWN_MARKET_KEYS


class TeamAliasCache:
    """In-memory cache of (sport_id, alias) -> canonical_name.

    On a cache miss we look up the DB; if still missing we insert a new row
    with canonical_name = raw alias and log a warning. This follows the Week 1
    spec of 'auto-insert as its own canonical'.
    """

    def __init__(self) -> None:
        self._cache: dict[tuple[int, str], str] = {}

    async def warm(self, pool: asyncpg.Pool) -> None:
        rows = await pool.fetch(
            "SELECT sport_id, alias, canonical_name FROM team_aliases"
        )
        for r in rows:
            self._cache[(r["sport_id"], r["alias"])] = r["canonical_name"]
        log.info("team_alias_cache_warmed", count=len(self._cache))

    async def canonical(
        self,
        conn: asyncpg.Connection,
        sport_id: int,
        raw_name: str,
    ) -> str:
        """Return the canonical team name, inserting a new alias row if unseen."""
        key = (sport_id, raw_name)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        row = await conn.fetchrow(
            "SELECT canonical_name FROM team_aliases WHERE sport_id = $1 AND alias = $2",
            sport_id,
            raw_name,
        )
        if row is not None:
            canonical = row["canonical_name"]
            self._cache[key] = canonical
            return canonical

        # Unseen alias — auto-insert as its own canonical.
        await conn.execute(
            """
            INSERT INTO team_aliases (sport_id, canonical_name, alias)
            VALUES ($1, $2, $2)
            ON CONFLICT (sport_id, alias) DO NOTHING
            """,
            sport_id,
            raw_name,
        )
        self._cache[key] = raw_name
        log.warning(
            "new_team_alias_created",
            sport_id=sport_id,
            raw_name=raw_name,
            canonical=raw_name,
        )
        return raw_name
