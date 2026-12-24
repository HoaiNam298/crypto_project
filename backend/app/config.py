from pathlib import Path

from pydantic import Field, SecretStr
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
