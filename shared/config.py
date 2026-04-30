"""Application settings loaded from environment variables."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


def _split_csv(raw: str) -> list[str]:
    return [x.strip() for x in raw.split(",") if x.strip()]


class Settings(BaseSettings):
    """All environment-driven configuration for evbot services."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str
    redis_url: str

    odds_provider: str = "theoddsapi"
    theoddsapi_key: str = ""
    theoddsapi_poll_interval_seconds: int = 30

    # Raw CSV from env; use the parsed properties below.
    sports_to_track: str = ""
    markets_to_track: str = ""
    books_to_track: str = ""
    odds_regions: str = ""

    log_level: str = "INFO"
    log_format: str = "json"

    @property
    def sports(self) -> list[str]:
        return _split_csv(self.sports_to_track)

    @property
    def markets(self) -> list[str]:
        return _split_csv(self.markets_to_track)

    @property
    def books(self) -> list[str]:
        return _split_csv(self.books_to_track)

    @property
    def regions(self) -> list[str]:
        return _split_csv(self.odds_regions)


def load_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
