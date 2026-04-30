"""Ingestion service entrypoint.

Polls each configured sport on a fixed interval, writes odds to Postgres,
and publishes change notifications to Redis. Shuts down gracefully on
SIGTERM/SIGINT (finishes the in-flight cycle before exiting).
"""
from __future__ import annotations

import asyncio
import signal
import sys
import time
import uuid
from contextlib import suppress

import structlog

from ingestion.normalizer import TeamAliasCache
from ingestion.providers import TheOddsApiProvider
from ingestion.providers.base import OddsProvider
from ingestion.writer import OddsWriter, RefMaps
from shared.config import load_settings
from shared.db import close_pool, create_pool
from shared.logging import configure_logging, get_logger
from shared.redis_client import close_client, create_client


async def _poll_sport(
    sport_key: str,
    provider: OddsProvider,
    writer: OddsWriter,
    markets: list[str],
    regions: list[str],
    log: structlog.stdlib.BoundLogger,
) -> None:
    start = time.monotonic()
    try:
        response = await provider.fetch_odds(sport_key, markets=markets, regions=regions)
    except Exception as exc:  # noqa: BLE001
        log.exception("provider_fetch_failed", sport=sport_key, error=str(exc))
        return

    counts = await writer.write_events(sport_key, response.events)
    elapsed_ms = int((time.monotonic() - start) * 1000)

    remaining = response.requests_remaining
    used = response.requests_used
    ctx = {
        "sport": sport_key,
        "events_returned": len(response.events),
        "events_written": counts["events"],
        "snapshots_written": counts["snapshots"],
        "changes_published": counts["changes"],
        "elapsed_ms": elapsed_ms,
        "requests_remaining": remaining,
        "requests_used": used,
    }

    # Warn when <10% of the observed quota is left. We infer total from
    # (remaining + used) since The Odds API doesn't expose plan size.
    if remaining is not None and used is not None and (remaining + used) > 0:
        if remaining < (remaining + used) * 0.10:
            log.warning("api_quota_low", **ctx)
            return

    log.info("sport_polled", **ctx)


async def _run(stop: asyncio.Event) -> int:
    settings = load_settings()
    configure_logging(
        level=settings.log_level,
        json_format=(settings.log_format.lower() == "json"),
    )
    log = get_logger("ingestion.main")

    sports = settings.sports
    markets = settings.markets
    books = settings.books
    regions = settings.regions

    log.info(
        "startup",
        provider=settings.odds_provider,
        sports=sports,
        markets=markets,
        books=books,
        regions=regions,
        poll_interval=settings.theoddsapi_poll_interval_seconds,
    )

    if not sports:
        log.error("no_sports_configured")
        return 2
    if not markets:
        log.error("no_markets_configured")
        return 2
    if not regions:
        log.error("no_regions_configured")
        return 2

    pool = await create_pool(settings.database_url)
    redis = await create_client(settings.redis_url)

    provider: OddsProvider
    if settings.odds_provider == "theoddsapi":
        provider = TheOddsApiProvider(api_key=settings.theoddsapi_key)
    else:
        log.error("unknown_provider", provider=settings.odds_provider)
        await close_client(redis)
        await close_pool(pool)
        return 2

    ref = await RefMaps.load(pool)
    aliases = TeamAliasCache()
    await aliases.warm(pool)

    writer = OddsWriter(
        pool=pool,
        redis=redis,
        ref=ref,
        aliases=aliases,
        tracked_book_keys=set(books),
    )

    interval = settings.theoddsapi_poll_interval_seconds

    try:
        while not stop.is_set():
            cycle_id = uuid.uuid4().hex[:12]
            cycle_start = time.monotonic()

            structlog.contextvars.clear_contextvars()
            structlog.contextvars.bind_contextvars(cycle_id=cycle_id)
            log.info("cycle_start", sports=sports)

            # Sequential within a cycle: deterministic, easy to reason about,
            # and ~6 sports * ~1s per call fits comfortably in a 30s budget.
            for sport_key in sports:
                if stop.is_set():
                    break
                await _poll_sport(
                    sport_key=sport_key,
                    provider=provider,
                    writer=writer,
                    markets=markets,
                    regions=regions,
                    log=log,
                )

            cycle_elapsed = time.monotonic() - cycle_start
            log.info("cycle_end", elapsed_s=round(cycle_elapsed, 2))

            if cycle_elapsed > interval:
                log.warning(
                    "cycle_overran_interval",
                    cycle_elapsed_s=round(cycle_elapsed, 2),
                    interval_s=interval,
                )

            sleep_for = max(0.0, interval - cycle_elapsed)
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=sleep_for)
    finally:
        structlog.contextvars.clear_contextvars()
        log.info("shutting_down")
        with suppress(Exception):
            await provider.aclose()
        with suppress(Exception):
            await close_client(redis)
        with suppress(Exception):
            await close_pool(pool)
        log.info("shutdown_complete")

    return 0


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    def _handle(*_: object) -> None:
        stop.set()

    if sys.platform == "win32":
        signal.signal(signal.SIGINT, _handle)
        with suppress(Exception):
            signal.signal(signal.SIGTERM, _handle)
    else:
        for sig in (signal.SIGINT, signal.SIGTERM):
            with suppress(NotImplementedError):
                loop.add_signal_handler(sig, _handle)


def main() -> int:
    stop = asyncio.Event()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _install_signal_handlers(loop, stop)
    try:
        return loop.run_until_complete(_run(stop))
    finally:
        loop.close()


if __name__ == "__main__":
    raise SystemExit(main())
