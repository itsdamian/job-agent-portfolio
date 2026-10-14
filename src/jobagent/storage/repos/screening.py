"""Postings waiting for first-pass screening, and the screening rows. Functions take a
Connection; callers own the transaction. Postings are read with plain SQL so this module
needs only the columns it names."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, insert, select, text

from jobagent.core.screening import PostingFacts
from jobagent.storage.tables import job_screening

_COLUMNS = "p.id, p.title, p.company, p.location, p.salary_text, p.snippet"


@dataclass(frozen=True, slots=True)
class PostingRow:
    id: int
    facts: PostingFacts


def _rows(result) -> list[PostingRow]:
    return [
        PostingRow(
            r.id,
            PostingFacts(
                title=r.title,
                company=r.company,
                location=r.location,
                salary_text=r.salary_text,
                snippet=r.snippet,
            ),
        )
        for r in result
    ]


def pending(conn: Connection, limit: int) -> list[PostingRow]:
    """New postings that have no screening row yet, oldest first (spec 4.1: only new ones)."""
    return _rows(
        conn.execute(
            text(
                f"SELECT {_COLUMNS} FROM job_posting p WHERE p.triage_status = 'new' "
                "AND NOT EXISTS (SELECT 1 FROM job_screening s WHERE s.posting_id = p.id) "
                "ORDER BY p.id LIMIT :limit"
            ),
            {"limit": limit},
        )
    )


def by_ids(conn: Connection, ids: Sequence[int]) -> list[PostingRow]:
    return _rows(
        conn.execute(
            text(f"SELECT {_COLUMNS} FROM job_posting p WHERE p.id = ANY(:ids) ORDER BY p.id"),
            {"ids": list(ids)},
        )
    )


def insert_screening(
    conn: Connection,
    posting_id: int,
    *,
    score: int,
    hard_filter_passed: bool,
    hard_filter_reasons: Sequence[str],
    matched_item_ids: Sequence[str],
    reason: str,
    version: str,
) -> int:
    return conn.execute(
        insert(job_screening)
        .values(
            posting_id=posting_id,
            score=score,
            hard_filter_passed=hard_filter_passed,
            hard_filter_reasons=list(hard_filter_reasons),
            matched_item_ids=list(matched_item_ids),
            reason=reason,
            screen_version=version,
        )
        .returning(job_screening.c.id)
    ).scalar_one()


def latest(conn: Connection, posting_id: int):
    return (
        conn.execute(
            select(job_screening)
            .where(job_screening.c.posting_id == posting_id)
            .order_by(job_screening.c.id.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
