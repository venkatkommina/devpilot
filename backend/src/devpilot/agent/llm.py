import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.exceptions import (
    ModelAuthenticationError,
    ModelError,
    ModelPermissionDeniedError,
    ModelRateLimitError,
)
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessageChunk
from langchain_core.runnables import Runnable

from devpilot.core.config import Settings

MAX_RETRIES = 2
REQUEST_TIMEOUT_SECONDS = 60

logger = logging.getLogger(__name__)


class LLMError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def create_chat_model(settings: Settings) -> BaseChatModel:
    key = settings.llm_api_key
    if not settings.llm_model or key is None:
        raise LLMError("llm_not_configured", "No language model is configured.")
    options: dict[str, Any] = {
        "api_key": key.get_secret_value(),
        "timeout": REQUEST_TIMEOUT_SECONDS,
        # retries happen here, so they're the same for every provider
        "max_retries": 0,
    }
    if settings.llm_provider == "openai":
        options["stream_usage"] = True
    model: BaseChatModel = init_chat_model(
        settings.llm_model, model_provider=settings.llm_provider, **options
    )
    return model


async def invoke[T](
    runnable: Runnable[LanguageModelInput, T], messages: LanguageModelInput, *, delay: float
) -> T:
    attempt = 0
    while True:
        try:
            return await runnable.ainvoke(messages)
        except Exception as exc:
            await _wait_or_raise(exc, attempt, delay)
            attempt += 1


async def stream(
    model: BaseChatModel,
    messages: LanguageModelInput,
    on_text: Callable[[str], Awaitable[None]],
    *,
    delay: float,
) -> AIMessageChunk:
    attempt = 0
    while True:
        response: AIMessageChunk | None = None
        chunks = aiter(model.astream(messages))
        while True:
            try:
                chunk = await anext(chunks)
            except StopAsyncIteration:
                if response is None:
                    raise LLMError("llm_error", "The model returned nothing.") from None
                return response
            except Exception as exc:
                # once text has been sent to the client, starting over would repeat it
                sent = response is not None and bool(response.text)
                await _wait_or_raise(exc, MAX_RETRIES if sent else attempt, delay)
                break
            assert isinstance(chunk, AIMessageChunk)  # noqa: S101
            response = chunk if response is None else response + chunk
            if chunk.text:
                await on_text(str(chunk.text))
        attempt += 1


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, ModelError):
        return exc.is_retryable
    return isinstance(exc, (httpx.TransportError, TimeoutError))


async def _wait_or_raise(exc: Exception, attempt: int, delay: float) -> None:
    # never the message: providers can quote parts of the API key in it
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    details = {
        "error": type(exc).__name__,
        "provider_status": status if isinstance(status, int) else None,
        "attempt": attempt + 1,
    }
    if attempt < MAX_RETRIES and is_retryable(exc):
        logger.warning("model call failed, retrying", extra=details)
        await asyncio.sleep(delay * 2**attempt)
        return
    logger.error("model call failed", extra=details)
    raise _to_llm_error(exc) from exc


def _to_llm_error(exc: Exception) -> LLMError:
    if isinstance(exc, ModelRateLimitError):
        return LLMError("llm_rate_limited", "The model provider's rate limit was reached.")
    if isinstance(exc, (ModelAuthenticationError, ModelPermissionDeniedError)):
        return LLMError("llm_auth_error", "The model provider rejected the API key.")
    return LLMError("llm_error", "The model provider request failed.")
