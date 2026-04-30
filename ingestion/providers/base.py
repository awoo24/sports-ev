"""Abstract odds provider interface.

Every concrete provider (The Odds API, OpticOdds, etc.) implements this contract
so the rest of the ingestion pipeline is decoupled from the upstream source.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from shared.models import ProviderResponse


class OddsProvider(ABC):
    """Interface all odds providers must implement."""

    @abstractmethod
    async def fetch_odds(
        self,
        sport_key: str,
        markets: list[str],
        regions: list[str],
    ) -> ProviderResponse:
        """Fetch current odds for one sport across the configured markets/regions."""
        raise NotImplementedError

    @abstractmethod
    async def aclose(self) -> None:
        """Release held resources (HTTP sessions, etc.)."""
        raise NotImplementedError
