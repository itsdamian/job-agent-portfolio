"""LLM access behind one interface (plan D1, D2). The vendor SDKs are imported only here."""

from jobagent.llm.anthropic_provider import AnthropicProvider
from jobagent.llm.base import (
    DataBlock,
    Effort,
    Instruction,
    LLMConfigError,
    LLMConnectionError,
    LLMError,
    LLMMaxTokensError,
    LLMProvider,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequestError,
    LLMResponseError,
    LLMServerError,
    LLMStatusError,
    LLMUsage,
    StructuredResult,
    UserBlock,
)
from jobagent.llm.fake import FakeProvider, RecordedCall, UnregisteredCallError
from jobagent.llm.keycheck import KeyStatus, check_anthropic_key, check_openai_key
from jobagent.llm.openai_provider import OpenAIProvider
from jobagent.llm.prompts import (
    Prompt,
    PromptError,
    PromptFormatError,
    PromptLibrary,
    PromptNotFoundError,
    prompt_library,
)
from jobagent.llm.router import RoutingProvider, build_provider

__all__ = [
    "AnthropicProvider",
    "DataBlock",
    "Effort",
    "FakeProvider",
    "Instruction",
    "KeyStatus",
    "LLMConfigError",
    "LLMConnectionError",
    "LLMError",
    "LLMMaxTokensError",
    "LLMProvider",
    "LLMRateLimitError",
    "LLMRefusalError",
    "LLMRequestError",
    "LLMResponseError",
    "LLMServerError",
    "LLMStatusError",
    "LLMUsage",
    "OpenAIProvider",
    "Prompt",
    "PromptError",
    "PromptFormatError",
    "PromptLibrary",
    "PromptNotFoundError",
    "RecordedCall",
    "RoutingProvider",
    "StructuredResult",
    "UnregisteredCallError",
    "UserBlock",
    "build_provider",
    "check_anthropic_key",
    "check_openai_key",
    "prompt_library",
]
