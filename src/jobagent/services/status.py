"""What the home page needs to know about the daily import (spec 4.1, 7)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, text

from jobagent.storage.repos import ingest as repo

# daily.run_daily records a failed run with the Gmail error text when the token is missing,
# revoked or expired; those messages all tell the user to run this command.
REAUTH_MARKER = "jobagent gmail auth"


@dataclass(frozen=True, slots=True)
class IngestRunInfo:
    id: int
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    emails_processed: int
    new_jobs: int
    duplicate_jobs: int
    error: str | None


@dataclass(frozen=True, slots=True)
class IngestStatus:
    running: bool
    last_run: IngestRunInfo | None
    last_success_at: datetime | None
    parser_alert: dict[str, Any] | None  # the latest successful run's day-level failure rate
    needs_reauth: bool  # the latest run failed because the Gmail token is no longer good


def ingest_status(engine: Engine) -> IngestStatus:
    with engine.connect() as conn:
        last = conn.execute(
            text(
                "SELECT id, trigger, status, started_at, finished_at, emails_processed, "
                "new_jobs, duplicate_jobs, error FROM ingest_run ORDER BY id DESC LIMIT 1"
            )
        ).first()
        success = conn.execute(
            text(
                "SELECT finished_at, source_stats FROM ingest_run WHERE status = 'succeeded' "
                "ORDER BY id DESC LIMIT 1"
            )
        ).first()
    info = None if last is None else IngestRunInfo(*last)
    alert = None
    if success is not None and isinstance(success.source_stats, dict):
        alert = success.source_stats.get("parser_alert")
    return IngestStatus(
        running=info is not None and info.status == "running",
        last_run=info,
        last_success_at=None if success is None else success.finished_at,
        parser_alert=alert,
        needs_reauth=bool(
            info is not None
            and info.status == "failed"
            and info.error
            and REAUTH_MARKER in info.error
        ),
    )


def import_is_running(engine: Engine) -> bool:
    """True if another process holds the import's advisory lock right now."""
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if repo.try_lock(conn):
            repo.unlock(conn)
            return False
        return True
