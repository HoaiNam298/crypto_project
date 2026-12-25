from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", hide_input_in_errors=True
    )

    app_env: str = "local"
    postgres_db: str = "khoaluan_crypto"
    postgres_user: str = "khoaluan"
    postgres_password: SecretStr
    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=55432, ge=1, le=65535)
    openai_api_key: SecretStr = SecretStr("")
    worker_interval_seconds: int = Field(default=10, ge=1, le=60)
    market_underlying_types: str = "COIN"
    market_excluded_symbols: str = ""
    max_live_delay_seconds: int = Field(default=30, ge=1, le=120)
    source_stale_seconds: int = Field(default=30, ge=5, le=120)
    market_refresh_seconds: int = Field(default=30, ge=10, le=300)
    recovery_interval_seconds: int = Field(default=60, ge=10, le=300)
    preview_flush_seconds: float = Field(default=1, ge=0.5, le=5)
    auth_allowed_origins: str = (
        "http://127.0.0.1:8080,http://localhost:8080,http://127.0.0.1:4200,http://localhost:4200"
    )
    auth_cookie_secure: bool = False
    auth_session_hours: int = Field(default=8, ge=1, le=24)
    auth_idle_minutes: int = Field(default=30, ge=5, le=120)
    auth_seed_admin_email: str = "admin@local.test"
    auth_seed_admin_password: SecretStr = SecretStr("")
    auth_seed_user_email: str = "user@local.test"
    auth_seed_user_password: SecretStr = SecretStr("")
    backtest_max_references: int = Field(default=20000, ge=1, le=100000)
    backtest_daily_user: int = Field(default=10, ge=1, le=1000)
    backtest_daily_total: int = Field(default=40, ge=1, le=10000)
    backtest_active_total: int = Field(default=4, ge=1, le=100)
    backtest_timeout_seconds: int = Field(default=600, ge=10, le=3600)

    @property
    def allowed_origins(self):
        return [origin.strip() for origin in self.auth_allowed_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def validate_auth(self):
        from urllib.parse import urlsplit

        if not self.allowed_origins:
            raise ValueError("AUTH_ORIGINS_REQUIRED")
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or "*" in origin
            ):
                raise ValueError("INVALID_AUTH_ORIGIN")
        if self.app_env not in {"local", "test"}:
            if not self.auth_cookie_secure or any(
                not o.startswith("https://") for o in self.allowed_origins
            ):
                raise ValueError("HTTPS_AND_SECURE_COOKIE_REQUIRED")
        return self

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )
