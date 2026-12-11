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
