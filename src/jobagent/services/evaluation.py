"""What the retrieval evaluation needs from the application (spec R5): a throw-away database
with the demo experience in it, and the two search routes one at a time.

The database is created next to the configured one, migrated, filled and dropped again; the
configured database itself is never read or written.
"""

import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, make_url, text

from jobagent.retrieval.embedder import (
    Embedder,
    EmbedderError,
    EmbeddingInfo,
    embedder_from_settings,
)
from jobagent.retrieval.search import lexical_ids, vector_ids
from jobagent.services import experience
from jobagent.settings import Settings
from jobagent.storage import migrate
from jobagent.storage.db import make_engine

__all__ = ["EmbedderError", "Index", "seeded_index"]

DATABASE_PREFIX = "jobagent_eval_"


@dataclass
class Index:
    """The seeded throw-away database and the embedder that filled it."""

    engine: Engine
    embedder: Embedder

    def info(self) -> EmbeddingInfo:
        return self.embedder.info()

    def item_ids(self) -> set[str]:
        with self.engine.connect() as conn:
            return set(conn.execute(text("SELECT id FROM experience_item")).scalars())

    def lexical(self, query: str, tags: Sequence[str] | None, include_private: bool) -> list[str]:
        with self.engine.begin() as conn:
            return lexical_ids(conn, query, tags=tags, include_private=include_private)

    def embed_query(self, query: str) -> list[float]:
        return self.embedder.embed_query(query)

    def vector(
        self, query_vector: Sequence[float], tags: Sequence[str] | None, include_private: bool
    ) -> list[str]:
        with self.engine.begin() as conn:
            return vector_ids(conn, query_vector, tags=tags, include_private=include_private)

    def similarity(self, query_vector: Sequence[float], item_id: str) -> float:
        literal = "[" + ",".join(repr(float(v)) for v in query_vector) + "]"
        with self.engine.connect() as conn:
            value = conn.execute(
                text(
                    "SELECT 1 - (embedding <=> CAST(:q AS vector)) FROM experience_item "
                    "WHERE id = :id"
                ),
                {"q": literal, "id": item_id},
            ).scalar_one()
        return float(value)


@contextmanager
def seeded_index(
    settings: Settings, seed: Path, *, embedder: Embedder | None = None
) -> Iterator[Index]:
    """A fresh database holding ``seed``, dropped on the way out, also after a failure."""
    embedder = embedder or embedder_from_settings(settings)
    url = make_url(settings.database_url)
    name = DATABASE_PREFIX + secrets.token_hex(6)
    scratch = url.set(database=name).render_as_string(hide_password=False)
    admin = make_engine(settings.database_url).execution_options(isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        try:
            migrate.upgrade(scratch, "head")
            engine = make_engine(scratch)
            try:
                scratch_settings = settings.model_copy(update={"database_url": scratch})
                experience.import_experience(
                    seed, scratch_settings, embedder=embedder, engine=engine
                )
                yield Index(engine, embedder)
            finally:
                engine.dispose()
        finally:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()
