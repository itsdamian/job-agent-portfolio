"""Reservations against the daily LLM budget. Functions take a Connection; the caller owns
the transaction and must call ``lock`` first when it will decide and then reserve."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Connection, func, insert, select, text, update

from jobagent.storage.tables import budget_reservation

# One lock key for the whole budget: spending is checked and reserved by one writer at a time.
_LOCK_KEY = 0x6A6F626167656E74  # "jobagent"


def lock(conn: Connection) -> None:
    """Wait for any other budget decision in progress; held until the transaction ends."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})


def open_reserved(conn: Connection, since: datetime) -> Decimal:
    """USD set aside by runs that started at or after ``since`` and are not finished."""
    total = conn.execute(
        select(func.coalesce(func.sum(budget_reservation.c.amount_usd), 0)).where(
            budget_reservation.c.at >= since,
            budget_reservation.c.released_at.is_(None),
        )
    ).scalar_one()
    return Decimal(total)


def started_between(conn: Connection, since: datetime, until: datetime) -> int:
    """Postings prepared in [since, until), finished or not. A posting counts once however many
    reservations it made (parse, assess, draft, an edit, a rewrite are one job to the person); a
    reservation that lost its posting counts by itself."""
    return conn.execute(
        select(
            func.count(
                func.distinct(
                    func.coalesce(budget_reservation.c.posting_id, -budget_reservation.c.id)
                )
            )
        )
        .select_from(budget_reservation)
        .where(budget_reservation.c.at >= since, budget_reservation.c.at < until)
    ).scalar_one()


def posting_started_between(
    conn: Connection, posting_id: int | None, since: datetime, until: datetime
) -> bool:
    """Whether this posting already has a reservation in [since, until)."""
    if posting_id is None:
        return False
    return (
        conn.execute(
            select(budget_reservation.c.id)
            .where(
                budget_reservation.c.posting_id == posting_id,
                budget_reservation.c.at >= since,
                budget_reservation.c.at < until,
            )
            .limit(1)
        ).first()
        is not None
    )


def reserve(
    conn: Connection,
    *,
    amount_usd: Decimal,
    posting_id: int | None,
    confirmed: bool,
    at: datetime,
) -> int:
    return conn.execute(
        insert(budget_reservation)
        .values(amount_usd=amount_usd, posting_id=posting_id, confirmed=confirmed, at=at)
        .returning(budget_reservation.c.id)
    ).scalar_one()


def release(conn: Connection, reservation_id: int, *, at: datetime) -> bool:
    """False when it was already released (or does not exist): releasing twice is harmless."""
    result = conn.execute(
        update(budget_reservation)
        .where(
            budget_reservation.c.id == reservation_id, budget_reservation.c.released_at.is_(None)
        )
        .values(released_at=at)
    )
    return result.rowcount == 1
