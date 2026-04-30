"""Odds provider implementations."""
from ingestion.providers.base import OddsProvider
from ingestion.providers.theoddsapi import TheOddsApiProvider

__all__ = ["OddsProvider", "TheOddsApiProvider"]
