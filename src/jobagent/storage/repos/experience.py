"""experience_item persistence. Functions take a Connection so callers own the transaction."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from jobagent.core.experience import ExperienceItem
from jobagent.storage.tables import experience_item

# Advisory lock key for experience imports (arbitrary, fixed): ASCII "jaexpimp".
IMPORT_LOCK_KEY = 0x6A61657870696D70


def try_import_lock(conn: Connection) -> bool:
    """Take the transaction-scoped import lock; False if another import holds it."""
    return bool(
        conn.execute(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": IMPORT_LOCK_KEY}
        ).scalar_one()
    )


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
        "counts_toward_tenure": item.counts_toward_tenure,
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


def referenced_ids(conn: Connection, ids: Collection[str]) -> set[str]:
    """IDs that other records cite, so they must not be deleted (only deactivated).

    Sources: resume_version bullets' ``source_item_ids``, requirement_match
    ``evidence_item_ids`` and job_screening ``matched_item_ids``.
    """
    if not ids:
        return set()
    rows = conn.execute(
        text(
            "SELECT src.id FROM resume_version rv "
            "CROSS JOIN LATERAL jsonb_array_elements("
            "  CASE WHEN jsonb_typeof(rv.bullets) = 'array' THEN rv.bullets ELSE '[]'::jsonb END"
            ") AS b(bullet) "
            "CROSS JOIN LATERAL jsonb_array_elements_text("
            "  CASE WHEN jsonb_typeof(b.bullet -> 'source_item_ids') = 'array' "
            "       THEN b.bullet -> 'source_item_ids' ELSE '[]'::jsonb END"
            ") AS src(id) "
            "WHERE src.id = ANY(:ids) "
            "UNION "
            "SELECT unnest(evidence_item_ids) FROM requirement_match "
            "WHERE evidence_item_ids && CAST(:ids AS text[]) "
            "UNION "
            "SELECT unnest(matched_item_ids) FROM job_screening "
            "WHERE matched_item_ids && CAST(:ids AS text[])"
        ),
        {"ids": list(ids)},
    )
    return {row[0] for row in rows} & set(ids)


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


def list_active_items(conn: Connection, *, include_private: bool) -> dict[str, ExperienceItem]:
    """The active items a resume may use, by id. Private ones only when asked for."""
    statement = select(experience_item).where(experience_item.c.active.is_(True))
    if not include_private:
        statement = statement.where(experience_item.c.visibility == "public")
    items: dict[str, ExperienceItem] = {}
    for row in conn.execute(statement.order_by(experience_item.c.id)).mappings():
        fields: dict[str, Any] = {
            "id": row["id"],
            "kind": row["kind"],
            "org": row["org"],
            "period_start": row["period_start"].strftime("%Y-%m") if row["period_start"] else None,
            "period_end": row["period_end"].strftime("%Y-%m") if row["period_end"] else None,
            "text": row["text"],
            "metrics": row["metrics"],
            "tags": list(row["tags"]),
            "status": row["status"],
            "visibility": row["visibility"],
        }
        if row["kind"] == "role":
            fields["counts_toward_tenure"] = row["counts_toward_tenure"]
        items[row["id"]] = ExperienceItem.model_validate(fields)
    return items
