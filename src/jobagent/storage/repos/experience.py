"""experience_item persistence. Functions take a Connection so callers own the transaction."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from jobagent.core.experience import ExperienceItem
from jobagent.storage.tables import experience_item


@dataclass(frozen=True)
class StoredItem:
    """What the importer needs to know about a row already in the database."""

    id: str
    content_hash: str
    text: str
    active: bool
    has_embedding: bool


def load_stored(conn: Connection) -> dict[str, StoredItem]:
    rows = conn.execute(
        select(
            experience_item.c.id,
            experience_item.c.content_hash,
            experience_item.c.text,
            experience_item.c.active,
            experience_item.c.embedding.is_not(None),
        )
    )
    return {row[0]: StoredItem(*row) for row in rows}


def upsert(
    conn: Connection,
    item: ExperienceItem,
    *,
    search_text: str,
    content_hash: str,
    embedding: Sequence[float] | None,
) -> None:
    """Insert or update one item. ``embedding=None`` keeps the stored vector."""
    values: dict[str, Any] = {
        "id": item.id,
        "kind": item.kind,
        "org": item.org,
        "period_start": item.period_start,
        "period_end": item.period_end,
        "text": item.text,
        "metrics": item.metrics,
        "tags": list(item.tags),
        "status": item.status,
        "visibility": item.visibility,
        "search_text": search_text,
        "active": True,
        "content_hash": content_hash,
    }
    if embedding is not None:
        values["embedding"] = list(embedding)
    statement = insert(experience_item).values(**values)
    updates = {k: statement.excluded[k] for k in values if k != "id"}
    updates["updated_at"] = func.now()
    conn.execute(statement.on_conflict_do_update(index_elements=["id"], set_=updates))


def referenced_by_resumes(conn: Connection, ids: Collection[str]) -> set[str]:
    """IDs cited in any resume_version bullet's ``source_item_ids``."""
    if not ids:
        return set()
    rows = conn.execute(
        text(
            "SELECT DISTINCT src.id FROM resume_version rv "
            "CROSS JOIN LATERAL jsonb_array_elements(rv.bullets) AS b(bullet) "
            "CROSS JOIN LATERAL jsonb_array_elements_text("
            "  CASE WHEN jsonb_typeof(b.bullet -> 'source_item_ids') = 'array' "
            "       THEN b.bullet -> 'source_item_ids' ELSE '[]'::jsonb END"
            ") AS src(id) "
            "WHERE src.id = ANY(:ids)"
        ),
        {"ids": list(ids)},
    )
    return {row[0] for row in rows}


def deactivate(conn: Connection, ids: Collection[str]) -> None:
    if ids:
        conn.execute(
            update(experience_item)
            .where(experience_item.c.id.in_(list(ids)))
            .values(active=False, updated_at=func.now())
        )


def delete_items(conn: Connection, ids: Collection[str]) -> None:
    if ids:
        conn.execute(delete(experience_item).where(experience_item.c.id.in_(list(ids))))
