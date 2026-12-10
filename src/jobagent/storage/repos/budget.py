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


def open_reserved(conn: Connection, since: datetime, until: datetime) -> Decimal:
    """USD set aside by runs that started in [since, until) and are not finished."""
    total = conn.execute(
        select(func.coalesce(func.sum(budget_reservation.c.amount_usd), 0)).where(
            budget_reservation.c.at >= since,
            budget_reservation.c.at < until,
            budget_reservation.c.released_at.is_(None),
        )
    ).scalar_one()
    return Decimal(total)


def started_between(conn: Connection, since: datetime, until: datetime) -> int:
    """Runs that were allowed to start in [since, until), finished or not."""
    return conn.execute(
        select(func.count())
        .select_from(budget_reservation)
        .where(budget_reservation.c.at >= since, budget_reservation.c.at < until)
    ).scalar_one()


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
