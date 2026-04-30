"""The Odds API provider implementation.

Docs: https://the-odds-api.com/liveapi/guides/v4/
Relevant endpoint: GET /v4/sports/{sport}/odds
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import aiohttp
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from ingestion.providers.base import OddsProvider
from shared.logging import get_logger
from shared.models import BookQuote, MarketQuote, Outcome, ProviderEvent, ProviderResponse

log = get_logger(__name__)

_BASE_URL = "https://api.the-odds-api.com/v4"
_TIMEOUT = aiohttp.ClientTimeout(total=20)


def _decimal_to_american(decimal_odds: Decimal) -> int:
    """Convert decimal odds (> 1) to American odds, rounded to the nearest int."""
    d = float(decimal_odds)
    if d >= 2.0:
        return round((d - 1) * 100)
    return round(-100 / (d - 1))


class TheOddsApiProvider(OddsProvider):
    """Concrete OddsProvider for https://the-odds-api.com ."""

    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise ValueError("THEODDSAPI_KEY is required for TheOddsApiProvider")
        self._api_key = api_key
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=_TIMEOUT)
        return self._session

    async def aclose(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def fetch_odds(
        self,
        sport_key: str,
        markets: list[str],
        regions: list[str],
    ) -> ProviderResponse:
        url = f"{_BASE_URL}/sports/{sport_key}/odds"
        params = {
            "apiKey": self._api_key,
            "regions": ",".join(regions),
            "markets": ",".join(markets),
            "oddsFormat": "decimal",
            "dateFormat": "iso",
        }

        session = await self._get_session()
        payload: list[dict[str, Any]] | None = None
        remaining: int | None = None
        used: int | None = None

        retrying = AsyncRetrying(
            reraise=True,
            stop=stop_after_attempt(5),
            wait=wait_exponential(multiplier=1, min=1, max=30),
            retry=retry_if_exception_type((aiohttp.ClientError, TimeoutError)),
        )

        async for attempt in retrying:
            with attempt:
                async with session.get(url, params=params) as resp:
                    # Retry on server errors and rate-limit status
                    if resp.status >= 500 or resp.status == 429:
                        body = await resp.text()
                        raise aiohttp.ClientError(
                            f"The Odds API {resp.status}: {body[:200]}"
                        )
                    resp.raise_for_status()
                    payload = await resp.json()
                    remaining_hdr = resp.headers.get("x-requests-remaining")
                    used_hdr = resp.headers.get("x-requests-used")
                    remaining = int(remaining_hdr) if remaining_hdr else None
                    used = int(used_hdr) if used_hdr else None

        assert payload is not None
        events = [self._parse_event(raw) for raw in payload]

        return ProviderResponse(
            sport_key=sport_key,
            events=events,
            requests_remaining=remaining,
            requests_used=used,
        )

    @staticmethod
    def _parse_event(raw: dict[str, Any]) -> ProviderEvent:
        books: list[BookQuote] = []
        for bm in raw.get("bookmakers", []):
            markets: list[MarketQuote] = []
            for m in bm.get("markets", []):
                outcomes: list[Outcome] = []
                for oc in m.get("outcomes", []):
                    price = oc.get("price")
                    if price is None:
                        continue
                    try:
                        dec = Decimal(str(price))
                    except (ValueError, TypeError):
                        continue
                    if dec <= 1:
                        continue
                    point = oc.get("point")
                    point_dec = Decimal(str(point)) if point is not None else None
                    outcomes.append(
                        Outcome(
                            name=str(oc["name"]),
                            point=point_dec,
                            decimal_odds=dec,
                            american_odds=_decimal_to_american(dec),
                        )
                    )
                if outcomes:
                    markets.append(MarketQuote(market_key=str(m["key"]), outcomes=outcomes))
            if markets:
                books.append(BookQuote(book_key=str(bm["key"]), markets=markets))

        commence_raw = str(raw["commence_time"]).replace("Z", "+00:00")
        return ProviderEvent(
            external_id=str(raw["id"]),
            sport_key=str(raw["sport_key"]),
            home_team=str(raw["home_team"]),
            away_team=str(raw["away_team"]),
            commence_time=datetime.fromisoformat(commence_raw),
            completed=bool(raw.get("completed", False)),
            books=books,
        )
