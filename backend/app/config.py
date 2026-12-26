"""Application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for Twiggy Genie backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Twiggy Genie API"
    app_env: str = "development"

    database_url: str | None = Field(default=None, alias="DATABASE_URL")

    jwt_secret_key: str | None = Field(default=None, alias="JWT_SECRET_KEY")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_minutes: int = Field(default=1440, alias="JWT_EXPIRE_MINUTES")
    auth_rate_limit_max_requests: int = Field(
        default=120,
        alias="AUTH_RATE_LIMIT_MAX_REQUESTS",
    )
    auth_rate_limit_window_seconds: int = Field(
        default=60,
        alias="AUTH_RATE_LIMIT_WINDOW_SECONDS",
    )

    confirmation_ttl_minutes: int = Field(default=10, alias="CONFIRMATION_TTL_MINUTES")
    high_value_threshold_inr: int = Field(default=2000, alias="HIGH_VALUE_THRESHOLD_INR")
    eta_speed_kmh: float = Field(default=25.0, alias="ETA_SPEED_KMH")
    eta_buffer_minutes: int = Field(default=5, alias="ETA_BUFFER_MINUTES")

    order_simulator_enabled: bool = Field(default=True, alias="ORDER_SIMULATOR_ENABLED")
    order_simulator_step_seconds: float = Field(default=15.0, alias="ORDER_SIMULATOR_STEP_SECONDS")
    order_simulator_poll_seconds: float = Field(default=1.0, alias="ORDER_SIMULATOR_POLL_SECONDS")

    llm_provider: Literal["offline", "openai", "gemini", "anthropic"] = Field(
        default="offline",
        alias="LLM_PROVIDER",
    )
    llm_api_key: str | None = Field(default=None, alias="LLM_API_KEY")
    llm_model: str | None = Field(default=None, alias="LLM_MODEL")
    llm_base_url: str | None = Field(default=None, alias="LLM_BASE_URL")

    cors_origins_raw: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        alias="CORS_ORIGINS",
    )
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @property
    def cors_origins(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins_raw.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
