"""What the entry points (api, worker, mcp) need that is not a use case itself: the model
provider, the prompt library, the embedder, the database engine and the shared error types.
Entry points may import only services and core, so these are re-exported here."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine

from jobagent.llm.base import LLMError, LLMProvider
from jobagent.llm.prompts import PromptError, PromptLibrary, prompt_library
from jobagent.llm.router import build_provider
from jobagent.retrieval.embedder import Embedder, EmbedderError, embedder_from_settings
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine

__all__ = [
    "Embedder",
    "EmbedderError",
    "LLMError",
    "LLMProvider",
    "PromptError",
    "PromptLibrary",
    "Runtime",
    "build_runtime",
]


@dataclass(frozen=True, slots=True)
class Runtime:
    provider: LLMProvider
    library: PromptLibrary
    get_embedder: Callable[[], Embedder]
    engine: Engine


def build_runtime(settings: Settings, llm_settings: LLMSettings) -> Runtime:
    """The real provider (keys read lazily per vendor), prompts, embedder client and a pooled
    engine. The embedder is created on first use so endpoints that do not need it work
    without JOBAGENT_EMBEDDER_URL."""
    return Runtime(
        provider=build_provider(llm_settings),
        library=prompt_library(llm_settings),
        get_embedder=lambda: embedder_from_settings(settings),
        engine=make_engine(settings.database_url),
    )
