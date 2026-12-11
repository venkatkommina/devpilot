from typing import Literal

from pydantic import PositiveInt, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DATABASE_URL_SCHEME = "postgresql+asyncpg://"


class ConfigurationError(RuntimeError):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    cors_allowed_origins: str = "http://localhost:3000"
    database_url: SecretStr
    github_token: SecretStr | None = None
    ingest_max_tarball_bytes: PositiveInt = 50 * 1024 * 1024
    ingest_max_uncompressed_bytes: PositiveInt = 200 * 1024 * 1024
    ingest_max_files: PositiveInt = 5000
    ingest_max_file_bytes: PositiveInt = 512 * 1024
    mcp_server_url: str = "http://127.0.0.1:8001/mcp"
    mcp_server_token: SecretStr | None = None
    mcp_host: str = "127.0.0.1"
    mcp_port: PositiveInt = 8001

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(DATABASE_URL_SCHEME):
            raise ValueError(f"must start with {DATABASE_URL_SCHEME}")
        return value

    @field_validator("github_token", "mcp_server_token")
    @classmethod
    def _blank_token_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        return value if value and value.get_secret_value().strip() else None

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        problems = "\n".join(
            f"  {'.'.join(str(part) for part in error['loc']).upper()}: {error['msg']}"
            for error in exc.errors()
        )
        raise ConfigurationError(
            f"Invalid configuration. Set these environment variables (see .env.example):\n"
            f"{problems}"
        ) from None
