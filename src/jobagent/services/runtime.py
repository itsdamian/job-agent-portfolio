"""What the entry points (api, worker, mcp) need that is not a use case itself: the model
provider, the prompt library, the embedder, the database engine and the shared error types.
Entry points may import only services and core, so these are re-exported here."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine

from jobagent.core.pricing import PriceTable
from jobagent.llm.base import LLMError, LLMProvider
from jobagent.llm.prompts import PromptError, PromptLibrary, prompt_library
from jobagent.llm.recording import CallRecord, RecordingProvider, for_posting
from jobagent.llm.router import build_provider
from jobagent.retrieval.compat import EmbeddingMismatchError
from jobagent.retrieval.embedder import Embedder, EmbedderError, embedder_from_settings
from jobagent.services.capabilities import KeyHealth, KeyWatchingProvider
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import llm_call as llm_call_repo

__all__ = [
    "Embedder",
    "EmbedderError",
    "EmbeddingMismatchError",
    "LLMError",
    "LLMProvider",
    "PromptError",
    "PromptLibrary",
    "Runtime",
    "build_runtime",
    "for_posting",
    "recording_provider",
]


@dataclass(frozen=True, slots=True)
class Runtime:
    provider: LLMProvider
    library: PromptLibrary
    get_embedder: Callable[[], Embedder]
    engine: Engine
    key_health: KeyHealth


def recording_provider(
    provider: LLMProvider, engine: Engine, llm_settings: LLMSettings
) -> RecordingProvider:
    """``provider`` with every call written to the llm_call table (plan F2)."""
    prices = PriceTable.with_overrides(llm_settings.price_overrides)

    def sink(record: CallRecord) -> None:
        with engine.begin() as conn:
            llm_call_repo.add(
                conn,
                purpose=record.purpose,
                model=record.model,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
                cost_usd=record.cost_usd,
                status=record.status,
                posting_id=record.posting_id,
                prompt_label=record.prompt_label,
            )

    return RecordingProvider(provider, sink, prices)


def build_runtime(settings: Settings, llm_settings: LLMSettings) -> Runtime:
    """The real provider (keys read lazily per vendor) that records its cost, prompts,
    embedder client and a pooled engine. The embedder is created on first use so endpoints
    that do not need it work without JOBAGENT_EMBEDDER_URL."""
    engine = make_engine(settings.database_url)
    key_health = KeyHealth()
    return Runtime(
        provider=KeyWatchingProvider(
            recording_provider(build_provider(llm_settings), engine, llm_settings), key_health
        ),
        library=prompt_library(llm_settings),
        get_embedder=lambda: embedder_from_settings(settings),
        engine=engine,
        key_health=key_health,
    )
