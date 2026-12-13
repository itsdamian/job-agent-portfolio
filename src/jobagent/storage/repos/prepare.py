"""prepare_run: one row per step of a "prepare application" run. Callers own the transaction."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Connection, text


@dataclass(frozen=True, slots=True)
class StepRow:
    run_id: int
    step: str
    status: str
    error: str | None
    estimate_usd: Decimal
    reservation_id: int | None
    resume_version_id: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


_COLUMNS = (
    "run_id, step, status, error, estimate_usd, reservation_id, resume_version_id, "
    "created_at, started_at, finished_at"
)


def _row(r) -> StepRow:
    return StepRow(r[0], r[1], r[2], r[3], Decimal(r[4]), r[5], r[6], r[7], r[8], r[9])


def create_run(
    conn: Connection,
    posting_id: int,
    steps: list[tuple[str, str]],
    *,
    estimate_usd: Decimal,
    reservation_id: int | None,
    now: datetime,
) -> int:
    """A new run with ``(step, status)`` rows ('pending' or 'skipped'); returns its run id."""
    run_id = conn.execute(text("SELECT nextval('prepare_run_run_id_seq')")).scalar_one()
    for step, status in steps:
        conn.execute(
            text(
                "INSERT INTO prepare_run (run_id, posting_id, step, status, estimate_usd, "
                "reservation_id, created_at, finished_at) VALUES (:r, :p, :s, :st, :e, :res, :now, "
                "CASE WHEN :st = 'skipped' THEN :now END)"
            ),
            {"r": run_id, "p": posting_id, "s": step, "st": status, "e": estimate_usd,
             "res": reservation_id, "now": now},
        )  # fmt: skip
    return int(run_id)


def latest_run(conn: Connection, posting_id: int) -> list[StepRow]:
    rows = conn.execute(
        text(
            f"SELECT {_COLUMNS} FROM prepare_run WHERE posting_id = :p AND run_id = "
            "(SELECT max(run_id) FROM prepare_run WHERE posting_id = :p) ORDER BY id"
        ),
        {"p": posting_id},
    ).all()
    return [_row(r) for r in rows]


def set_step(
    conn: Connection,
    run_id: int,
    step: str,
    status: str,
    *,
    now: datetime,
    error: str | None = None,
    resume_version_id: int | None = None,
) -> None:
    conn.execute(
        text(
            "UPDATE prepare_run SET status = :st, error = :err, "
            "resume_version_id = coalesce(:rv, resume_version_id), "
            "started_at = CASE WHEN :st = 'running' THEN :now ELSE started_at END, "
            "finished_at = CASE WHEN :st IN ('running', 'pending') THEN NULL ELSE :now END "
            "WHERE run_id = :r AND step = :s"
        ),
        {"st": status, "err": error, "rv": resume_version_id, "now": now, "r": run_id, "s": step},
    )


def fail_unfinished(conn: Connection, run_id: int, *, error: str, now: datetime) -> None:
    """Mark the steps of a run that never finished (the process died) as failed."""
    conn.execute(
        text(
            "UPDATE prepare_run SET status = 'failed', error = :e, finished_at = :now "
            "WHERE run_id = :r AND status IN ('pending', 'running')"
        ),
        {"e": error, "now": now, "r": run_id},
    )


def lock_posting(conn: Connection, posting_id: int) -> None:
    """Transaction-scoped: one run being set up for a posting at a time."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:k, :p)"), {"k": 0x6A617072, "p": posting_id})
