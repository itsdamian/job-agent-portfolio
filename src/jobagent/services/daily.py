"""The scheduled job: import the day's alert emails, then screen the new postings."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine

from jobagent.ingest.gmail import GmailError
from jobagent.ingest.parsers.base import ParserRegistry
from jobagent.ingest.parsers.fallback import PROMPT_NAME as ALERT_FALLBACK_PROMPT
from jobagent.ingest.parsers.fallback import LLMFallbackParser
from jobagent.ingest.registry import default_registry
from jobagent.ingest.source import MailSource
from jobagent.llm.base import LLMError, LLMProvider
from jobagent.llm.prompts import PromptLibrary, prompt_library
from jobagent.llm.router import build_provider
from jobagent.retrieval.embedder import Embedder, EmbedderError, embedder_from_settings
from jobagent.services.capabilities import KeyHealth, KeyWatchingProvider
from jobagent.services.gmail import build_gmail_client
from jobagent.services.ingest import IngestResult, run_ingest
from jobagent.services.runtime import recording_provider
from jobagent.services.screening import ScreeningSummary, screen_pending
from jobagent.settings import GmailSettings, LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.files import FileStore, FileStoreError, LocalFileStore
from jobagent.storage.repos import ingest as ingest_repo

log = logging.getLogger(__name__)

# Errors whose messages are written without tokens, mail content or response bodies.
SAFE_ERRORS = (GmailError, FileStoreError, LLMError)


@dataclass(frozen=True, slots=True)
class DailyDeps:
    """What a daily run needs besides the settings; tests pass scripted ones."""

    make_source: Callable[[], MailSource]
    registry: ParserRegistry
    store: FileStore
    provider: LLMProvider
    library: PromptLibrary
    embedder: Embedder


@dataclass(frozen=True, slots=True)
class DailyResult:
    ingest: IngestResult
    screening: ScreeningSummary | None  # None when screening could not run
    screening_error: str | None = None  # why, in words that are safe to log


def build_daily_deps(
    settings: Settings,
    llm_settings: LLMSettings,
    gmail_settings: GmailSettings,
    *,
    engine: Engine | None = None,
    key_health: KeyHealth | None = None,
) -> DailyDeps:
    """The real mailbox, parsers, file store, models and embedder, from the environment.
    Model calls are recorded in llm_call through ``engine`` (the app's, or a new one); with
    ``key_health`` they also report a rejected key to it."""
    provider: LLMProvider = recording_provider(
        build_provider(llm_settings), engine or make_engine(settings.database_url), llm_settings
    )
    if key_health is not None:
        provider = KeyWatchingProvider(provider, key_health)
    library = prompt_library(llm_settings)
    fallback = LLMFallbackParser(
        provider, library.load(ALERT_FALLBACK_PROMPT), model=llm_settings.small_model
    )
    return DailyDeps(
        make_source=lambda: build_gmail_client(gmail_settings),
        registry=default_registry(fallback),
        store=LocalFileStore(settings.data_dir),
        provider=provider,
        library=library,
        embedder=embedder_from_settings(settings),
    )


def run_daily(
    settings: Settings,
    llm_settings: LLMSettings,
    deps: DailyDeps,
    *,
    trigger: str = "scheduled",
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    engine: Engine | None = None,
) -> DailyResult:
    """Import, then screen. An import that cannot start (no or revoked Gmail token) is
    recorded as a failed run, so the home page can say "needs re-authorisation", and then
    raised. Screening trouble (the model or the embedder is down) never undoes the import:
    the postings stay unscreened and the next run picks them up."""
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        try:
            source = deps.make_source()
        except GmailError as exc:
            _record_failed_start(engine, trigger, now(), str(exc))
            raise
        result = run_ingest(
            settings, source, deps.registry, deps.store, trigger=trigger, now=now, engine=engine
        )
        try:
            summary = screen_pending(
                settings,
                llm_settings,
                deps.provider,
                deps.library,
                deps.embedder,
                engine=engine,
            )
        except (LLMError, EmbedderError) as exc:
            log.warning("screening failed after the import: %s", type(exc).__name__)
            return DailyResult(result, None, type(exc).__name__)
        return DailyResult(result, summary)
    finally:
        if own_engine:
            engine.dispose()


def last_successful_import(settings: Settings, *, engine: Engine | None = None) -> datetime | None:
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            return ingest_repo.last_success(conn)
    finally:
        if own_engine:
            engine.dispose()


def _record_failed_start(engine: Engine, trigger: str, at: datetime, error: str) -> None:
    with engine.begin() as conn:
        run_id = ingest_repo.start_run(conn, trigger, at)
        ingest_repo.finish_run(
            conn,
            run_id,
            status="failed",
            finished_at=at,
            emails_processed=0,
            source_stats={},
            new_jobs=0,
            duplicate_jobs=0,
            error=error[:300],
        )
