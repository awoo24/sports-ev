"""Pydantic v2 models shared across services."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Outcome(BaseModel):
    """One outcome within a market at a specific book."""

    model_config = ConfigDict(frozen=True)

    name: str
    point: Decimal | None = None
    decimal_odds: Decimal
    american_odds: int


class MarketQuote(BaseModel):
    """A market (h2h/spreads/totals) with its outcomes at one book."""

    market_key: str
    outcomes: list[Outcome]


class BookQuote(BaseModel):
    """All markets a single bookmaker is offering on one event."""

    book_key: str
    markets: list[MarketQuote]


class ProviderEvent(BaseModel):
    """A single event as returned by an odds provider (before DB persistence)."""

    external_id: str
    sport_key: str
    home_team: str
    away_team: str
    commence_time: datetime
    completed: bool = False
    books: list[BookQuote] = Field(default_factory=list)


class ProviderResponse(BaseModel):
    """Response wrapper including rate-limit metadata."""

    sport_key: str
    events: list[ProviderEvent]
    requests_remaining: int | None = None
    requests_used: int | None = None


class OddsSnapshotRow(BaseModel):
    """One row written to the odds_snapshots hypertable."""

    event_id: UUID
    book_id: int
    market_id: int
    outcome_name: str
    outcome_point: Decimal | None
    decimal_odds: Decimal
    american_odds: int
    updated_at: datetime
