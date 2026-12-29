"""Application settings loaded from environment variables (12-factor style)."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    app_env: str = "development"
    log_level: str = "INFO"
    # Required. There is no usable default, so the service cannot start with a known key.
    api_key: str = Field(default="", validate_default=True)
    database_url: str = "sqlite:///./dev.db"

    # Default rolling-window size (hours) used by the findings/alerting engine
    # when a threshold rule does not specify its own window.
    rolling_window_hours: float = Field(default=8.0, gt=0)
    # Default thresholds used when seeding a machine without explicit rules.
    default_oee_threshold: float = Field(default=0.60, ge=0, le=1)
    default_availability_threshold: float = Field(default=0.70, ge=0, le=1)

    # Where to read PLC signals from. Only used by oee_monitor.gateway_sync.
    gateway_url: str = ""
    gateway_api_key: str = ""
    gateway_interval_s: float = Field(default=5.0, gt=0)

    # Raw signals older than this are deleted by oee_monitor.purge and once an hour by the sync.
    # 0 keeps them forever. Events and reports are not affected.
    signal_retention_days: int = Field(default=0, ge=0)

    @field_validator("api_key")
    @classmethod
    def reject_missing_or_placeholder_key(cls, v: str) -> str:
        if len(v) < 8 or v == "dev-insecure-key" or v.startswith("change-me"):
            raise ValueError(
                "set API_KEY to a long random value, for example from: openssl rand -hex 32"
            )
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
