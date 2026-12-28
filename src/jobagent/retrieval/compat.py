"""Refuse to mix vectors of different embedding models (spec R4.3).

``embedding_meta`` (one row) says which model made the stored vectors. Every retrieval and
every write of vectors checks the running embedder against it first.
"""

from sqlalchemy import Connection, text

from jobagent.retrieval.embedder import EmbedderError, EmbeddingInfo

REBUILD_HINT = "run `jobagent embeddings rebuild --confirm` to re-embed with the current model"


class EmbeddingMismatchError(EmbedderError):
    """The stored vectors were made by a different model than the embedder runs now."""


def stored_info(conn: Connection) -> EmbeddingInfo | None:
    row = conn.execute(
        text("SELECT model, revision, dim, passage_prefix FROM embedding_meta")
    ).one_or_none()
    return EmbeddingInfo(*row) if row else None


def has_vectors(conn: Connection) -> bool:
    return bool(
        conn.execute(
            text("SELECT EXISTS (SELECT 1 FROM experience_item WHERE embedding IS NOT NULL)")
        ).scalar_one()
    )


def describe(info: EmbeddingInfo) -> str:
    prefix = f", passage prefix {info.passage_prefix!r}" if info.passage_prefix else ""
    return f"{info.model}@{info.revision[:8]} ({info.dim} dimensions{prefix})"


def check_compatible(conn: Connection, current: EmbeddingInfo) -> None:
    """Raise EmbeddingMismatchError if there are vectors that ``current`` did not make.

    Run inside a transaction: the table lock taken first keeps a concurrent rebuild from
    swapping the vectors between this check and the queries that follow it.
    """
    conn.execute(text("LOCK TABLE experience_item IN ACCESS SHARE MODE"))
    stored = stored_info(conn)
    if stored == current or not has_vectors(conn):
        return
    made_by = describe(stored) if stored else "an unrecorded model"
    raise EmbeddingMismatchError(
        f"stored vectors were made by {made_by} but the embedder runs {describe(current)}; "
        f"{REBUILD_HINT}"
    )
