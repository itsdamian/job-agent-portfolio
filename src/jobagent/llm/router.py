"""Pick the vendor from the model name, so callers only deal with one provider object."""

import re
from collections.abc import Callable, Sequence
from functools import cache

from pydantic import BaseModel

from jobagent.llm.anthropic_provider import AnthropicProvider
from jobagent.llm.base import (
    Effort,
    LLMConfigError,
    LLMProvider,
    StructuredResult,
    UserBlock,
)
from jobagent.llm.openai_provider import OpenAIProvider
from jobagent.settings import LLMSettings

_OPENAI_MODEL = re.compile(r"(gpt-|chatgpt-|o\d)")


class RoutingProvider(LLMProvider):
    """``claude-*`` goes to Anthropic, ``gpt-*`` / ``o<digit>*`` to OpenAI.

    Backends are built on first use, so a missing OpenAI key only matters once an OpenAI
    model is requested.
    """

    def __init__(
        self,
        anthropic: Callable[[], LLMProvider],
        openai: Callable[[], LLMProvider],
    ) -> None:
        self._anthropic = cache(anthropic)
        self._openai = cache(openai)

    def structured[T: BaseModel](
        self,
        system: str,
        user_blocks: Sequence[UserBlock],
        schema: type[T],
        *,
        model: str,
        effort: Effort | None = None,
        max_tokens: int,
    ) -> StructuredResult[T]:
        if model.startswith("claude-"):
            backend = self._anthropic()
        elif _OPENAI_MODEL.match(model):
            backend = self._openai()
        else:
            raise LLMConfigError(f"cannot tell which provider serves model {model!r}")
        return backend.structured(
            system, user_blocks, schema, model=model, effort=effort, max_tokens=max_tokens
        )


def build_provider(settings: LLMSettings) -> RoutingProvider:
    """The real provider, configured from the environment (keys never leave SecretStr here)."""

    def anthropic_backend() -> LLMProvider:
        key = settings.anthropic_api_key
        if key is None:
            raise LLMConfigError("ANTHROPIC_API_KEY is not set")
        return AnthropicProvider(key.get_secret_value(), timeout=settings.llm_timeout)

    def openai_backend() -> LLMProvider:
        key = settings.openai_api_key
        if key is None:
            raise LLMConfigError("OPENAI_API_KEY is not set")
        return OpenAIProvider(key.get_secret_value(), timeout=settings.llm_timeout)

    return RoutingProvider(anthropic_backend, openai_backend)
