"""Application settings loaded from environment variables (12-factor style)."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"
    api_key: str = Field(default="dev-insecure-key", min_length=8)
    database_url: str = "sqlite:///./dev.db"

    # Default rolling-window size (hours) used by the findings/alerting engine
    # when a threshold rule does not specify its own window.
    rolling_window_hours: float = Field(default=8.0, gt=0)
    # Default thresholds used when seeding a machine without explicit rules.
    default_oee_threshold: float = Field(default=0.60, ge=0, le=1)
    default_availability_threshold: float = Field(default=0.70, ge=0, le=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
