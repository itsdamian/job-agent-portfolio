"""Import bookkeeping and postings found in alert emails. Functions take a Connection;
callers own the transaction."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, text, update

from jobagent.storage.tables import alert_email, ingest_run, job_posting

LOCK_NAME = "jobagent.ingest"


def try_lock(conn: Connection) -> bool:
    """Take the import's session-level advisory lock; False if another import holds it.
    The lock lives as long as the connection (use an autocommit connection and keep it open
    for the whole run)."""
    return bool(
        conn.execute(
            text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": LOCK_NAME}
        ).scalar_one()
    )


def unlock(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": LOCK_NAME})


def is_locked(conn: Connection, name: str = LOCK_NAME) -> bool:
    """Does any session hold the import's advisory lock? Looked up in ``pg_locks``: the lock is
    never taken, so asking cannot make a starting import (the 06:30 run, the watchdog) fail
    its own ``try_lock``. ``pg_advisory_lock(bigint)`` stores the high half of the key in
    ``classid`` and the low half in ``objid`` (``objsubid`` 1 marks the one-argument form)."""
    return bool(
        conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
                "AND objsubid = 1 "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                "AND ((classid::bigint << 32) | objid::bigint) = hashtext(:name)::bigint)"
            ),
            {"name": name},
        ).scalar_one()
    )


def fail_stale_runs(conn: Connection, now: datetime) -> int:
    """Runs still marked running while we hold the lock were interrupted (crash, kill)."""
    result = conn.execute(
        update(ingest_run)
        .where(ingest_run.c.status == "running")
        .values(status="failed", finished_at=now, error="interrupted before it finished")
    )
    return result.rowcount


def start_run(conn: Connection, trigger: str, now: datetime) -> int:
    return conn.execute(
        insert(ingest_run)
        .values(
            trigger=trigger,
            started_at=now,
            status="running",
            emails_processed=0,
            source_stats={},
            new_jobs=0,
            duplicate_jobs=0,
        )
        .returning(ingest_run.c.id)
    ).scalar_one()


def finish_run(
    conn: Connection,
    run_id: int,
    *,
    status: str,
    finished_at: datetime,
    emails_processed: int,
    source_stats: dict[str, Any],
    new_jobs: int,
    duplicate_jobs: int,
    error: str | None = None,
) -> None:
    conn.execute(
        update(ingest_run)
        .where(ingest_run.c.id == run_id)
        .values(
            status=status,
            finished_at=finished_at,
            emails_processed=emails_processed,
            source_stats=source_stats,
            new_jobs=new_jobs,
            duplicate_jobs=duplicate_jobs,
            error=error,
        )
    )


def processed_ids(conn: Connection, ids: Sequence[str]) -> set[str]:
    """Which of ``ids`` are already recorded as alert emails."""
    if not ids:
        return set()
    rows = conn.execute(
        select(alert_email.c.gmail_message_id).where(alert_email.c.gmail_message_id.in_(ids))
    )
    return {row[0] for row in rows}


def insert_alert_email(
    conn: Connection,
    *,
    message_id: str,
    source: str,
    received_at: datetime,
    parse_status: str,
    job_count: int,
    parser_version: str,
    raw_file_key: str | None,
    run_id: int,
) -> int:
    return conn.execute(
        insert(alert_email)
        .values(
            gmail_message_id=message_id,
            source=source,
            received_at=received_at,
            parse_status=parse_status,
            job_count=job_count,
            parser_version=parser_version,
            raw_file_key=raw_file_key,
            ingest_run_id=run_id,
        )
        .returning(alert_email.c.id)
    ).scalar_one()


@dataclass(frozen=True, slots=True)
class NewPosting:
    source: str
    source_job_id: str | None
    url: str
    company: str
    title: str
    location: str | None
    salary_text: str | None
    snippet: str | None
    dedupe_key: str
    alert_email_id: int | None  # None: not from an email (the sample postings)


def find_duplicate(
    conn: Connection,
    *,
    source: str,
    source_job_id: str | None,
    url: str,
    dedupe_key: str,
    cross_source_key: bool,
) -> int | None:
    """The existing posting this job repeats, if any (spec 4.1 step 5, plan D5).

    First the source's own id (or, when the link carries none, the normalised link itself);
    then, across sources only, the same company + title key. The same key within one source
    is not a duplicate: two listings of one title at one company can be two openings.
    """
    if source_job_id is not None:
        by_id = conn.execute(
            select(job_posting.c.id).where(
                job_posting.c.source == source, job_posting.c.source_job_id == source_job_id
            )
        ).scalar()
        if by_id is not None:
            return by_id
    else:
        by_url = conn.execute(
            select(job_posting.c.id)
            .where(job_posting.c.source == source, job_posting.c.url == url)
            .order_by(job_posting.c.id)
            .limit(1)
        ).scalar()
        if by_url is not None:
            return by_url
    if cross_source_key:
        return conn.execute(
            select(job_posting.c.id)
            .where(job_posting.c.dedupe_key == dedupe_key, job_posting.c.source != source)
            .order_by(job_posting.c.id)
            .limit(1)
        ).scalar()
    return None


def bump_seen(conn: Connection, posting_id: int) -> None:
    conn.execute(
        update(job_posting)
        .where(job_posting.c.id == posting_id)
        .values(seen_count=job_posting.c.seen_count + 1)
    )


def has_postings(conn: Connection) -> bool:
    return conn.execute(select(job_posting.c.id).limit(1)).first() is not None


def delete_postings(conn: Connection, ids: Sequence[int]) -> None:
    conn.execute(delete(job_posting).where(job_posting.c.id.in_(ids)))


def insert_posting(conn: Connection, posting: NewPosting) -> int:
    return conn.execute(
        insert(job_posting)
        .values(
            source=posting.source,
            source_job_id=posting.source_job_id,
            url=posting.url,
            company=posting.company,
            title=posting.title,
            location=posting.location,
            salary_text=posting.salary_text,
            snippet=posting.snippet,
            jd_status="snippet_only",
            dedupe_key=posting.dedupe_key,
            seen_count=1,
            triage_status="new",
            alert_email_id=posting.alert_email_id,
        )
        .returning(job_posting.c.id)
    ).scalar_one()


def parse_counts_between(conn: Connection, start: datetime, end: datetime) -> tuple[int, int]:
    """(failed, total) alert emails recorded by runs that started in [start, end)."""
    row = conn.execute(
        select(
            func.count().filter(alert_email.c.parse_status == "failed"),
            func.count(),
        )
        .select_from(alert_email.join(ingest_run, alert_email.c.ingest_run_id == ingest_run.c.id))
        .where(ingest_run.c.started_at >= start, ingest_run.c.started_at < end)
    ).one()
    return int(row[0]), int(row[1])


def last_success(conn: Connection) -> datetime | None:
    """When the most recent successful import finished."""
    return conn.execute(
        select(func.max(ingest_run.c.finished_at)).where(ingest_run.c.status == "succeeded")
    ).scalar()
