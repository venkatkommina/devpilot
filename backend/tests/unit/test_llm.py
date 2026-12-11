import httpx
import pytest
from langchain_core.exceptions import ModelAuthenticationError, ModelRateLimitError
from pydantic import SecretStr

from devpilot.agent import llm
from tests.conftest import UNREACHABLE_DATABASE_URL, make_settings
from tests.fakes import FakeModel, say


async def test_retries_a_transient_error() -> None:
    model = FakeModel(script=[ModelRateLimitError(), httpx.ConnectError("x"), say("ok")])

    response = await llm.invoke(model, "hi", delay=0)

    assert response.text == "ok"


async def test_gives_up_after_two_retries() -> None:
    model = FakeModel(script=[ModelRateLimitError() for _ in range(3)])

    with pytest.raises(llm.LLMError) as excinfo:
        await llm.invoke(model, "hi", delay=0)

    assert excinfo.value.code == "llm_rate_limited"
    assert len(model.requests) == 3


@pytest.mark.parametrize(
    ("error", "code"),
    [(ModelAuthenticationError(), "llm_auth_error"), (ValueError("bad"), "llm_error")],
)
async def test_does_not_retry_a_permanent_error(error: Exception, code: str) -> None:
    model = FakeModel(script=[error])

    with pytest.raises(llm.LLMError) as excinfo:
        await llm.invoke(model, "hi", delay=0)

    assert excinfo.value.code == code
    assert len(model.requests) == 1


async def test_a_stream_that_fails_before_any_text_is_retried() -> None:
    model = FakeModel(script=[ModelRateLimitError(), say("hello")])
    received: list[str] = []

    async def collect(text: str) -> None:
        received.append(text)

    response = await llm.stream(model, "hi", collect, delay=0)

    assert received == ["hello"]
    assert response.text == "hello"
    assert response.usage_metadata is not None


async def test_the_error_does_not_repeat_the_provider_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = FakeModel(script=[ValueError("Incorrect API key provided: sk-secret")])

    with pytest.raises(llm.LLMError) as excinfo:
        await llm.invoke(model, "hi", delay=0)

    assert "sk-secret" not in excinfo.value.message
    assert "sk-secret" not in caplog.text


@pytest.mark.parametrize(
    ("provider", "key_field", "class_name"),
    [
        ("anthropic", "anthropic_api_key", "ChatAnthropic"),
        ("openai", "openai_api_key", "ChatOpenAI"),
        ("google_genai", "google_api_key", "ChatGoogleGenerativeAI"),
    ],
)
def test_builds_a_model_for_each_provider(provider: str, key_field: str, class_name: str) -> None:
    settings = make_settings(UNREACHABLE_DATABASE_URL).model_copy(
        update={"llm_provider": provider, "llm_model": "some-model", key_field: SecretStr("k")}
    )

    assert type(llm.create_chat_model(settings)).__name__ == class_name


def test_a_missing_key_is_a_clear_error() -> None:
    settings = make_settings().model_copy(
        update={"llm_model": "some-model", "anthropic_api_key": None}
    )

    with pytest.raises(llm.LLMError) as excinfo:
        llm.create_chat_model(settings)

    assert excinfo.value.code == "llm_not_configured"
