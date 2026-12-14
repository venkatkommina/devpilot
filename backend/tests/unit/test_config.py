from pathlib import Path

import pytest

from devpilot.core.config import ConfigurationError, Settings, load_settings

VALID_URL = "postgresql+asyncpg://user:pw@localhost:5432/db"


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    workdir = tmp_path / "backend"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def test_missing_database_url_fails_with_a_clear_message() -> None:
    with pytest.raises(ConfigurationError, match="DATABASE_URL: Field required"):
        load_settings()


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)

    settings = load_settings()

    assert settings.app_env == "local"
    assert settings.log_level == "INFO"
    assert settings.log_format == "json"
    assert settings.cors_origins == ["http://localhost:3000"]


def test_reads_dotenv_from_the_parent_directory(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        f"APP_ENV=production   # inline comment\nDATABASE_URL={VALID_URL}\n"
        "DEVPILOT_ACCESS_KEY=k\nUNRELATED=1\n",
        encoding="utf-8",
    )

    settings = load_settings()

    assert settings.app_env == "production"
    assert settings.database_url.get_secret_value() == VALID_URL


def test_rejects_a_non_asyncpg_url_without_echoing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:hunter2@localhost/db")

    with pytest.raises(ConfigurationError, match="DATABASE_URL") as excinfo:
        load_settings()

    assert "hunter2" not in str(excinfo.value)


def test_database_password_is_hidden_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:hunter2@localhost/db")

    assert "hunter2" not in repr(load_settings())


def test_cors_origins_are_split(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://a.test, http://b.test,")

    assert load_settings().cors_origins == ["http://a.test", "http://b.test"]


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_github_token_counts_as_unset(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("GITHUB_TOKEN", value)

    assert load_settings().github_token is None


def test_github_token_is_hidden_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_value")

    assert "ghp_secret_value" not in repr(load_settings())


def test_production_refuses_to_start_without_an_access_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(ConfigurationError, match="DEVPILOT_ACCESS_KEY must be set"):
        load_settings()

    monkeypatch.setenv("DEVPILOT_ACCESS_KEY", "   ")
    with pytest.raises(ConfigurationError, match="DEVPILOT_ACCESS_KEY must be set"):
        load_settings()

    monkeypatch.setenv("DEVPILOT_ACCESS_KEY", "k")
    assert load_settings().app_env == "production"


def test_an_embedded_mcp_server_needs_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("MCP_EMBEDDED", "true")

    with pytest.raises(ConfigurationError, match="MCP_SERVER_TOKEN must be set"):
        load_settings()


SIGN_IN = {
    "AUTH_MODE": "github",
    "GITHUB_OAUTH_CLIENT_ID": "client-id",
    "GITHUB_OAUTH_CLIENT_SECRET": "client-secret-value",
    "ALLOWED_GITHUB_IDS": "101, 202",
    "PUBLIC_API_URL": "https://api.example.test/",
    "WEB_APP_URL": "https://ui.example.test",
    "CORS_ALLOWED_ORIGINS": "https://ui.example.test/",
}


def configure(monkeypatch: pytest.MonkeyPatch, values: dict[str, str]) -> None:
    for name, value in {"DATABASE_URL": VALID_URL, **values}.items():
        monkeypatch.setenv(name, value)


def test_sign_in_settings_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    configure(monkeypatch, {**SIGN_IN, "APP_ENV": "production"})

    settings = load_settings()

    assert settings.resolved_auth_mode == "github"
    assert settings.github_allowlist == {101, 202}
    assert settings.public_api_url == "https://api.example.test"
    assert settings.cors_origins == ["https://ui.example.test"]
    assert "client-secret-value" not in repr(settings)


@pytest.mark.parametrize(
    "name",
    [
        "GITHUB_OAUTH_CLIENT_ID",
        "GITHUB_OAUTH_CLIENT_SECRET",
        "ALLOWED_GITHUB_IDS",
        "PUBLIC_API_URL",
        "WEB_APP_URL",
    ],
)
def test_sign_in_needs_every_setting(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    configure(monkeypatch, {**SIGN_IN, name: ""})

    with pytest.raises(ConfigurationError, match=name):
        load_settings()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"CORS_ALLOWED_ORIGINS": "https://other.test"}, "must include WEB_APP_URL"),
        ({"CORS_ALLOWED_ORIGINS": "https://ui.example.test,*"}, "not \\*"),
        ({"ALLOWED_GITHUB_IDS": "101,octocat"}, "numeric GitHub user ids"),
        ({"WEB_APP_URL": "https://ui.example.test/app"}, "with no path"),
        ({"PUBLIC_API_URL": "api.example.test"}, "with no path"),
        ({"APP_ENV": "production", "PUBLIC_API_URL": "http://api.example.test"}, "https"),
    ],
)
def test_unsafe_sign_in_settings_stop_startup(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, str], message: str
) -> None:
    configure(monkeypatch, {**SIGN_IN, **changes})

    with pytest.raises(ConfigurationError, match=message):
        load_settings()


@pytest.mark.parametrize(
    ("values", "mode"),
    [
        ({}, "none"),
        ({"AUTH_MODE": ""}, "none"),
        ({"DEVPILOT_ACCESS_KEY": "k"}, "key"),
        ({"DEVPILOT_ACCESS_KEY": "k", "AUTH_MODE": "none"}, "none"),
    ],
)
def test_the_auth_mode_follows_the_access_key_unless_set(
    monkeypatch: pytest.MonkeyPatch, values: dict[str, str], mode: str
) -> None:
    configure(monkeypatch, values)

    assert load_settings().resolved_auth_mode == mode


def test_key_mode_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    configure(monkeypatch, {"AUTH_MODE": "key"})

    with pytest.raises(ConfigurationError, match="DEVPILOT_ACCESS_KEY must be set"):
        load_settings()


def test_production_cannot_be_left_open(monkeypatch: pytest.MonkeyPatch) -> None:
    configure(
        monkeypatch, {"APP_ENV": "production", "AUTH_MODE": "none", "DEVPILOT_ACCESS_KEY": "k"}
    )

    with pytest.raises(ConfigurationError, match="AUTH_MODE=none is not allowed"):
        load_settings()
