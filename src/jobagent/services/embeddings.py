"""Which model the stored vectors belong to: check, report, and re-embed (spec R4)."""

import logging
from dataclasses import asdict, dataclass

import psycopg
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from jobagent.retrieval.compat import (
    EmbeddingMismatchError,
    check_compatible,
    describe,
    has_vectors,
    stored_info,
)
from jobagent.retrieval.embedder import (
    Embedder,
    EmbedderError,
    EmbeddingInfo,
    embedder_from_settings,
)
from jobagent.settings import Settings
from jobagent.storage.db import first_line, make_engine, scrub_password
from jobagent.storage.repos import embeddings as repo
from jobagent.storage.repos import experience as experience_repo

__all__ = [
    "EmbedderError",
    "EmbeddingMismatchError",
    "EmbeddingsDatabaseError",
    "MAX_INDEXED_DIM",
    "RebuildError",
    "Status",
    "adopt_if_empty",
    "describe",
    "ensure_ready",
    "rebuild",
    "status",
    "warn_on_mismatch",
]

log = logging.getLogger("jobagent.embeddings")

MAX_INDEXED_DIM = repo.MAX_INDEXED_DIM


class EmbeddingsDatabaseError(Exception):
    """A database operation failed. One line, never contains the password."""


class RebuildError(Exception):
    """The rebuild did not happen; the database is as it was."""


@dataclass(frozen=True)
class Status:
    stored: EmbeddingInfo | None
    current: EmbeddingInfo | None  # None: the embedder could not be asked
    current_error: str | None
    items: int
    embedded: int

    @property
    def compatible(self) -> bool | None:
        if self.current is None:
            return None
        return self.embedded == 0 or self.stored == self.current


def ensure_ready(engine: Engine, embedder: Embedder) -> None:
    """Fail before any paid model call if retrieval would refuse afterwards."""
    current = embedder.info()
    with engine.begin() as conn:
        check_compatible(conn, current)


def warn_on_mismatch(settings: Settings, engine: Engine | None = None) -> None:
    """At start-up: say so in the log. Retrieval itself refuses, so this never raises."""
    own_engine = engine is None
    try:
        engine = engine or make_engine(settings.database_url)
        ensure_ready(engine, embedder_from_settings(settings))
    except EmbeddingMismatchError as exc:
        log.error("retrieval is refused: %s", exc)
    except (EmbedderError, SQLAlchemyError, psycopg.Error) as exc:
        log.warning("could not check the embedding model yet (%s)", type(exc).__name__)
    finally:
        if own_engine and engine is not None:
            engine.dispose()


def adopt_if_empty(conn: Connection, current: EmbeddingInfo) -> None:
    """With no vectors stored there is nothing to mix: record ``current`` and index for it."""
    if stored_info(conn) == current or has_vectors(conn):
        return
    repo.lock_exclusive(conn)
    repo.clear_vectors(conn)
    repo.create_index(conn, current.dim)
    repo.set_meta(conn, **asdict(current))


def _database_error(exc: Exception, settings: Settings) -> str:
    orig = exc.orig if isinstance(exc, DBAPIError) else exc
    return scrub_password(first_line(str(orig)), settings.database_url)


def status(
    settings: Settings, *, embedder: Embedder | None = None, engine: Engine | None = None
) -> Status:
    current, current_error = None, None
    try:
        current = (embedder or embedder_from_settings(settings)).info()
    except EmbedderError as exc:
        current_error = str(exc)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            stored = stored_info(conn)
            items, embedded = repo.counts(conn)
    except (SQLAlchemyError, psycopg.Error) as exc:
        raise EmbeddingsDatabaseError(f"database error: {_database_error(exc, settings)}") from None
    finally:
        if own_engine:
            engine.dispose()
    return Status(stored, current, current_error, items, embedded)


def rebuild(
    settings: Settings, *, embedder: Embedder | None = None, engine: Engine | None = None
) -> tuple[EmbeddingInfo, int]:
    """Re-embed every item with the running model and switch the index, all or nothing.

    Embedding happens before the write transaction (it can take minutes); the transaction
    then checks that no item changed meanwhile.
    """
    embedder = embedder or embedder_from_settings(settings)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        current = embedder.info()
        if current.dim > repo.MAX_INDEXED_DIM:
            raise RebuildError(
                f"{current.model} has {current.dim} dimensions; the vector index supports at most "
                f"{repo.MAX_INDEXED_DIM}. Nothing changed."
            )
        with engine.connect() as conn:
            texts = repo.load_texts(conn)
        vectors = embedder.embed(list(texts.values()))
        if any(len(v) != current.dim for v in vectors) or embedder.info() != current:
            raise RebuildError("the embedder changed during the rebuild; nothing changed")
        with engine.begin() as conn:
            if not experience_repo.try_import_lock(conn):
                raise RebuildError(
                    "an experience import or another rebuild is running; nothing changed"
                )
            repo.lock_exclusive(conn)
            if repo.load_texts(conn) != texts:
                raise RebuildError("experience items changed during the rebuild; run it again")
            repo.clear_vectors(conn)
            repo.replace_vectors(conn, dict(zip(texts, vectors, strict=True)))
            repo.create_index(conn, current.dim)
            repo.set_meta(conn, **asdict(current))
    except (SQLAlchemyError, psycopg.Error) as exc:
        raise RebuildError(
            f"database error, nothing changed: {_database_error(exc, settings)}"
        ) from None
    finally:
        if own_engine:
            engine.dispose()
    return current, len(texts)
