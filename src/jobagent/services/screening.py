"""First-pass screening of postings that came in by email (spec 4.1, plan D6)."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Engine

from jobagent.agents.screen import PROMPT_NAME, ScreenOutcome, screen_posting
from jobagent.core.preference import JobPreference
from jobagent.core.screening import ScreenHit
from jobagent.llm.base import LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.retrieval.embedder import Embedder
from jobagent.retrieval.search import SearchHit
from jobagent.services.experience import search
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import preference as preference_repo
from jobagent.storage.repos import screening as repo

BATCH_LIMIT = 500
SNIPPET_QUERY_CHARS = 300
HITS_PER_POSTING = 10


@dataclass(frozen=True, slots=True)
class ScreeningSummary:
    screened: int
    filtered_out: int
    model_reasons: int
    template_reasons: int


def screen_pending(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    *,
    limit: int = BATCH_LIMIT,
    include_private: bool = False,
    engine: Engine | None = None,
) -> ScreeningSummary:
    """Screen the new postings that were not screened yet (run after each import)."""
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            rows = repo.pending(conn, limit)
        return _screen(
            settings, llm_settings, provider, library, embedder, rows, include_private, engine
        )
    finally:
        if own_engine:
            engine.dispose()


def screen_postings(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    posting_ids: Sequence[int],
    *,
    include_private: bool = False,
    engine: Engine | None = None,
) -> ScreeningSummary:
    """Screen the given postings again (e.g. after the search direction changed); each gets a
    new screening row and the daily list uses the latest."""
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            rows = repo.by_ids(conn, posting_ids)
        return _screen(
            settings, llm_settings, provider, library, embedder, rows, include_private, engine
        )
    finally:
        if own_engine:
            engine.dispose()


def _screen(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    rows: Sequence[repo.PostingRow],
    include_private: bool,
    engine: Engine,
) -> ScreeningSummary:
    if not rows:
        return ScreeningSummary(0, 0, 0, 0)
    with engine.connect() as conn:
        preference = preference_repo.get(conn) or JobPreference()
    prompt = library.load(PROMPT_NAME)
    screened = filtered = by_model = by_template = 0
    for row in rows:
        hits = [
            _hit(h)
            for h in search(
                settings,
                _query(row),
                k=HITS_PER_POSTING,
                include_private=include_private,
                embedder=embedder,
                engine=engine,
            )
        ]
        outcome = screen_posting(
            provider,
            prompt,
            preference,
            row.facts,
            hits,
            model=llm_settings.small_model,
            relevance_weight=settings.screen_relevance_weight,
        )
        _store(engine, row.id, outcome)
        screened += 1
        filtered += not outcome.hard_filter_passed
        by_model += outcome.reason_source == "model"
        by_template += outcome.reason_source == "template"
    return ScreeningSummary(screened, filtered, by_model, by_template)


def _query(row: repo.PostingRow) -> str:
    snippet = (row.facts.snippet or "")[:SNIPPET_QUERY_CHARS]
    return f"{row.facts.title} {snippet}".strip()


def _hit(hit: SearchHit) -> ScreenHit:
    return ScreenHit(hit.id, hit.score, tuple(hit.tags), hit.lexical_rank, hit.vector_rank)


def _store(engine: Engine, posting_id: int, outcome: ScreenOutcome) -> None:
    with engine.begin() as conn:
        repo.insert_screening(
            conn,
            posting_id,
            score=outcome.score,
            hard_filter_passed=outcome.hard_filter_passed,
            hard_filter_reasons=outcome.hard_filter_reasons,
            matched_item_ids=outcome.matched_item_ids,
            reason=outcome.reason,
            version=outcome.version,
        )
