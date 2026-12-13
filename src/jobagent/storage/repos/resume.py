"""The resume_version table: drafts, and the immutable approved snapshots (migration 0009).

Functions take a Connection; callers own the transaction. Once a row is approved the database
itself refuses to change or delete it, so nothing here can.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, insert, select, update

from jobagent.storage.tables import resume_version as t


@dataclass(frozen=True, slots=True)
class ResumeRow:
    id: int
    posting_id: int
    status: str
    career_window: str
    content: dict[str, Any] | None
    validation: dict[str, Any] | None
    source_record: dict[str, Any] | None
    pdf_path: str | None
    docx_key: str | None
    pdf_sha256: str | None
    docx_sha256: str | None
    cost_usd: Decimal
    graph_thread_id: str | None
    approved_at: datetime | None
    created_at: datetime


def _row(r: Any) -> ResumeRow:
    return ResumeRow(
        id=r.id,
        posting_id=r.posting_id,
        status=r.status,
        career_window=r.career_window,
        content=r.content,
        validation=r.validation,
        source_record=r.source_record,
        pdf_path=r.pdf_path,
        docx_key=r.docx_key,
        pdf_sha256=r.pdf_sha256,
        docx_sha256=r.docx_sha256,
        cost_usd=Decimal(r.cost_usd),
        graph_thread_id=r.graph_thread_id,
        approved_at=r.approved_at,
        created_at=r.created_at,
    )


def create_draft(
    conn: Connection,
    *,
    posting_id: int,
    career_window: str,
    content: dict[str, Any] | None = None,
    bullets: list[dict[str, Any]] | None = None,
    validation: dict[str, Any] | None = None,
    graph_thread_id: str | None = None,
) -> int:
    return conn.execute(
        insert(t)
        .values(
            posting_id=posting_id,
            career_window=career_window,
            content=content,
            bullets=bullets or [],
            validation=validation,
            graph_thread_id=graph_thread_id,
        )
        .returning(t.c.id)
    ).scalar_one()


def update_draft(
    conn: Connection,
    resume_id: int,
    *,
    content: dict[str, Any],
    bullets: list[dict[str, Any]],
    validation: dict[str, Any] | None,
    cost_usd: Decimal,
) -> bool:
    """Replace a draft's content. False when the row is not a draft (it is left untouched: an
    approved row would raise in the database, so this checks first)."""
    result = conn.execute(
        update(t)
        .where(t.c.id == resume_id, t.c.status == "draft")
        .values(content=content, bullets=bullets, validation=validation, cost_usd=cost_usd)
    )
    return result.rowcount == 1


def approve(
    conn: Connection,
    resume_id: int,
    *,
    content: dict[str, Any],
    bullets: list[dict[str, Any]],
    validation: dict[str, Any] | None,
    source_record: dict[str, Any],
    pdf_path: str,
    docx_key: str,
    pdf_sha256: str,
    docx_sha256: str,
    cost_usd: Decimal,
    approved_at: datetime,
) -> bool:
    """Turn a draft into an approved snapshot. False when it was not a draft."""
    result = conn.execute(
        update(t)
        .where(t.c.id == resume_id, t.c.status == "draft")
        .values(
            status="approved",
            content=content,
            bullets=bullets,
            validation=validation,
            source_record=source_record,
            pdf_path=pdf_path,
            docx_key=docx_key,
            pdf_sha256=pdf_sha256,
            docx_sha256=docx_sha256,
            cost_usd=cost_usd,
            approved_at=approved_at,
        )
    )
    return result.rowcount == 1


def get(conn: Connection, resume_id: int) -> ResumeRow | None:
    row = conn.execute(select(t).where(t.c.id == resume_id)).one_or_none()
    return None if row is None else _row(row)


def list_for_posting(
    conn: Connection, posting_id: int, *, status: str | None = None
) -> list[ResumeRow]:
    query = (
        select(t).where(t.c.posting_id == posting_id).order_by(t.c.created_at.desc(), t.c.id.desc())
    )
    if status:
        query = query.where(t.c.status == status)
    return [_row(r) for r in conn.execute(query)]


def list_approved(conn: Connection) -> list[ResumeRow]:
    query = select(t).where(t.c.status == "approved").order_by(t.c.approved_at, t.c.id)
    return [_row(r) for r in conn.execute(query)]
