from typing import Literal
from urllib.parse import urlsplit

from pydantic import (
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

DATABASE_URL_SCHEME = "postgresql+asyncpg://"

AuthMode = Literal["none", "github"]

# what an empty value (compose passes `NAME: ${NAME:-}`) means for these settings
BLANK_DEFAULTS: dict[str, object] = {
    "auth_mode": "none",
    "owner_github_id": None,
    "allow_any_github_user": False,
}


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
    mcp_embedded: bool = False
    llm_provider: Literal["anthropic", "openai", "google_genai"] = "anthropic"
    llm_model: str = ""
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    agent_max_tool_calls: PositiveInt = 25
    agent_run_timeout_seconds: PositiveFloat = 120
    # "none" has no users and lets anyone in; production refuses it
    auth_mode: AuthMode = "none"
    github_oauth_client_id: str = ""
    github_oauth_client_secret: SecretStr | None = None
    allowed_github_ids: str = ""
    # opt-in: any GitHub account may sign in and ALLOWED_GITHUB_IDS is ignored (AUTH_DESIGN.md)
    allow_any_github_user: bool = False
    public_api_url: str = ""
    web_app_url: str = ""
    session_ttl_days: PositiveInt = 7
    # only for migration 0004: who gets the conversations made before sign-in (0 = no sign-in)
    owner_github_id: NonNegativeInt | None = None
    daily_token_budget: PositiveInt = 2_000_000
    # these two apply to signed-in users only
    user_daily_token_budget: PositiveInt = 500_000
    # numeric GitHub ids exempt from both daily token budgets (the operator, while testing)
    unlimited_github_ids: str = ""
    max_active_runs_per_user: PositiveInt = 2
    rate_limit_per_minute: PositiveInt = 10
    trusted_proxy_count: NonNegativeInt = 0
    sse_heartbeat_seconds: PositiveFloat = 15

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(DATABASE_URL_SCHEME):
            raise ValueError(f"must start with {DATABASE_URL_SCHEME}")
        return value

    @field_validator(
        "github_token",
        "mcp_server_token",
        "anthropic_api_key",
        "openai_api_key",
        "google_api_key",
        "github_oauth_client_secret",
    )
    @classmethod
    def _blank_token_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        return value if value and value.get_secret_value().strip() else None

    @field_validator("auth_mode", "owner_github_id", "allow_any_github_user", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object, info: ValidationInfo) -> object:
        if isinstance(value, str) and not value.strip():
            return BLANK_DEFAULTS[str(info.field_name)]
        return value

    @field_validator("public_api_url", "web_app_url")
    @classmethod
    def _require_origin(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if value and (
            parts.scheme not in ("http", "https")
            or not parts.netloc
            or parts.path
            or parts.query
            or parts.fragment
        ):
            raise ValueError("must look like https://host, with no path")
        return value

    @field_validator("allowed_github_ids", "unlimited_github_ids")
    @classmethod
    def _require_numeric_ids(cls, value: str) -> str:
        if any(not part.strip().isdecimal() for part in value.split(",") if part.strip()):
            raise ValueError("must be a comma separated list of numeric GitHub user ids")
        return value

    @model_validator(mode="after")
    def _access_is_configured(self) -> "Settings":
        if "*" in self.cors_origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must list origins, not *")
        if self.app_env == "production" and self.auth_mode != "github":
            raise ValueError("AUTH_MODE must be github when APP_ENV=production")
        if self.auth_mode == "github":
            self._check_sign_in_settings()
        if self.mcp_embedded and self.mcp_server_token is None:
            raise ValueError("MCP_SERVER_TOKEN must be set when MCP_EMBEDDED is true")
        return self

    def _check_sign_in_settings(self) -> None:
        required: dict[str, object] = {
            "GITHUB_OAUTH_CLIENT_ID": self.github_oauth_client_id,
            "GITHUB_OAUTH_CLIENT_SECRET": self.github_oauth_client_secret,
            "PUBLIC_API_URL": self.public_api_url,
            "WEB_APP_URL": self.web_app_url,
        }
        if not self.allow_any_github_user:
            required["ALLOWED_GITHUB_IDS"] = self.github_allowlist
        if missing := [name for name, value in required.items() if not value]:
            raise ValueError(f"AUTH_MODE=github also needs: {', '.join(missing)}")
        if self.web_app_url not in self.cors_origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must include WEB_APP_URL")
        if self.app_env == "production" and not all(
            url.startswith("https://") for url in (self.public_api_url, self.web_app_url)
        ):
            raise ValueError("PUBLIC_API_URL and WEB_APP_URL must use https in production")

    @property
    def github_allowlist(self) -> frozenset[int]:
        return frozenset(int(part) for part in self.allowed_github_ids.split(",") if part.strip())

    @property
    def unlimited_users(self) -> frozenset[int]:
        return frozenset(int(part) for part in self.unlimited_github_ids.split(",") if part.strip())

    def may_sign_in(self, github_id: int) -> bool:
        """Whether this GitHub account may sign in and keep using a session."""
        return self.allow_any_github_user or github_id in self.github_allowlist

    @property
    def llm_api_key(self) -> SecretStr | None:
        keys = {
            "anthropic": self.anthropic_api_key,
            "openai": self.openai_api_key,
            "google_genai": self.google_api_key,
        }
        return keys[self.llm_provider]

    @property
    def cors_origins(self) -> list[str]:
        origins = (origin.strip().rstrip("/") for origin in self.cors_allowed_origins.split(","))
        return [origin for origin in origins if origin]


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
