"""embedding_meta and the vectors themselves. Functions take a Connection (caller's transaction)."""

from collections.abc import Mapping, Sequence

from sqlalchemy import Connection, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from jobagent.storage.tables import embedding_meta, experience_item

MAX_INDEXED_DIM = 2000  # pgvector's HNSW limit for the vector type
_INDEX = "ix_experience_item_embedding"


def load_texts(conn: Connection) -> dict[str, str]:
    """Id and embedding input of every item, inactive ones included."""
    statement = select(experience_item.c.id, experience_item.c.text).order_by(experience_item.c.id)
    return {row.id: row.text for row in conn.execute(statement)}


def counts(conn: Connection) -> tuple[int, int]:
    """(items, items with a vector)."""
    statement = select(func.count(), func.count(experience_item.c.embedding))
    total, embedded = conn.execute(statement).one()
    return total, embedded


def lock_exclusive(conn: Connection) -> None:
    conn.execute(text("LOCK TABLE experience_item IN ACCESS EXCLUSIVE MODE"))


def clear_vectors(conn: Connection) -> None:
    """Drop the index and every vector, leaving no old row version behind.

    A plain UPDATE is not enough: an index built later in the same transaction also evaluates
    ``embedding::vector(N)`` on the replaced versions and fails on the old dimension. A column
    rewrite copies live rows only. (Like any rewrite, it looks empty to a REPEATABLE READ
    snapshot taken before it; nothing here uses one.)
    """
    conn.execute(text(f"DROP INDEX IF EXISTS {_INDEX}"))
    conn.execute(
        text("ALTER TABLE experience_item ALTER COLUMN embedding TYPE vector USING NULL::vector")
    )


def create_index(conn: Connection, dim: int) -> None:
    if not 1 <= dim <= MAX_INDEXED_DIM:
        raise ValueError(f"the vector index supports 1 to {MAX_INDEXED_DIM} dimensions, not {dim}")
    conn.execute(
        text(
            f"CREATE INDEX {_INDEX} ON experience_item "
            f"USING hnsw ((embedding::vector({int(dim)})) vector_cosine_ops)"
        )
    )


def replace_vectors(conn: Connection, vectors: Mapping[str, Sequence[float]]) -> None:
    for item_id, vector in vectors.items():
        conn.execute(
            update(experience_item)
            .where(experience_item.c.id == item_id)
            .values(embedding=list(vector), updated_at=func.now())
        )


def set_meta(conn: Connection, *, model: str, revision: str, dim: int, passage_prefix: str) -> None:
    values = {"model": model, "revision": revision, "dim": dim, "passage_prefix": passage_prefix}
    statement = insert(embedding_meta).values(id=1, **values)
    conn.execute(
        statement.on_conflict_do_update(
            index_elements=["id"], set_={**values, "updated_at": func.now()}
        )
    )
