"""The daily import of job-alert emails (spec 4.1, plan D5).

Gmail -> files -> parsers -> normalised, de-duplicated postings -> database, in this order
for every message, one transaction per message. A run holds an advisory lock, so a second
import (manual while the schedule runs) is refused instead of racing; it writes an
``ingest_run`` row with what happened; and it flags the day when too many emails failed to
parse, which usually means a site changed its email format.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Engine

from jobagent.core.dedupe import dedupe_key
from jobagent.core.urls import InvalidJobUrlError, normalize_job_url
from jobagent.ingest.eml import read_alert
from jobagent.ingest.gmail import AlertEmail, GmailError
from jobagent.ingest.parsers.base import AlertJob, ParserRegistry
from jobagent.ingest.source import MailSource
from jobagent.settings import Settings
from jobagent.storage.db import make_engine
from jobagent.storage.files import FileStore, FileStoreError, validate_key
from jobagent.storage.repos import ingest as repo

FAILURE_ALERT_RATE = 0.20  # more than this share of a day's emails failing raises the alert
BATCH_SIZE = 20
MAX_FIELD_CHARS = 300
_SPACES = re.compile(r"\s+")


class IngestAlreadyRunningError(RuntimeError):
    """Another import holds the lock."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    run_id: int
    status: str
    emails_processed: int
    new_jobs: int
    duplicate_jobs: int
    source_stats: dict[str, Any]
    skipped: dict[str, dict[str, int]] = field(default_factory=dict)
    parser_alert: dict[str, Any] | None = None


@dataclass(slots=True)
class _Tally:
    emails: int = 0
    new_jobs: int = 0
    duplicate_jobs: int = 0
    dropped_jobs: int = 0
    by_source: dict[str, Counter] = field(default_factory=dict)

    def source(self, name: str) -> Counter:
        return self.by_source.setdefault(name, Counter())


def run_ingest(
    settings: Settings,
    source: MailSource,
    registry: ParserRegistry,
    store: FileStore,
    *,
    trigger: str = "manual",
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    engine: Engine | None = None,
    batch_size: int = BATCH_SIZE,
) -> IngestResult:
    """Import the alert emails ``source`` offers that are not recorded yet.

    Raises IngestAlreadyRunningError if another import is in progress. Any other failure is
    recorded on the run (status failed) and re-raised.
    """
    if trigger not in ("scheduled", "manual"):
        raise ValueError("trigger must be 'scheduled' or 'manual'")
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        # The lock lives on a connection of its own, idle (autocommit) for the whole run.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
            if not repo.try_lock(lock):
                raise IngestAlreadyRunningError("another import is already running")
            try:
                return _run(settings, source, registry, store, engine, trigger, now, batch_size)
            finally:
                repo.unlock(lock)
    finally:
        if own_engine:
            engine.dispose()


def _run(
    settings: Settings,
    source: MailSource,
    registry: ParserRegistry,
    store: FileStore,
    engine: Engine,
    trigger: str,
    now: Callable[[], datetime],
    batch_size: int,
) -> IngestResult:
    started = now()
    with engine.begin() as conn:
        repo.fail_stale_runs(conn, started)  # we hold the lock: any "running" row is dead
        run_id = repo.start_run(conn, trigger, started)
    tally = _Tally()
    skipped: Counter[tuple[str, str]] = Counter()
    try:
        ids = source.list_message_ids()
        with engine.connect() as conn:
            seen = repo.processed_ids(conn, ids)
        todo = [i for i in ids if i not in seen]
        for start in range(0, len(todo), batch_size):
            fetched = source.fetch_ids(todo[start : start + batch_size], skip=seen)
            for item in fetched.skipped:
                skipped[(item.reason, item.sender_domain or "unknown")] += 1
            for email in fetched.emails:
                _process_email(engine, store, registry, email, run_id, tally)
        finished = now()
        alert = _failure_alert(engine, settings, started)
        stats = _source_stats(tally, skipped, alert)
        with engine.begin() as conn:
            repo.finish_run(
                conn,
                run_id,
                status="succeeded",
                finished_at=finished,
                emails_processed=tally.emails,
                source_stats=stats,
                new_jobs=tally.new_jobs,
                duplicate_jobs=tally.duplicate_jobs,
            )
    except BaseException as exc:
        with engine.begin() as conn:
            repo.finish_run(
                conn,
                run_id,
                status="failed",
                finished_at=now(),
                emails_processed=tally.emails,
                source_stats=_source_stats(tally, skipped, None),
                new_jobs=tally.new_jobs,
                duplicate_jobs=tally.duplicate_jobs,
                error=_safe_error(exc),
            )
        raise
    return IngestResult(
        run_id=run_id,
        status="succeeded",
        emails_processed=tally.emails,
        new_jobs=tally.new_jobs,
        duplicate_jobs=tally.duplicate_jobs,
        source_stats=stats,
        skipped=_skipped_summary(skipped),
        parser_alert=alert,
    )


def _process_email(
    engine: Engine,
    store: FileStore,
    registry: ParserRegistry,
    email: AlertEmail,
    run_id: int,
    tally: _Tally,
) -> None:
    key = f"alerts/{email.message_id}.eml"
    validate_key(key)  # Gmail ids are lowercase hex; anything else is refused loudly
    store.put(key, email.raw)

    parser = registry.for_sender(email.sender_domain)
    source_name = parser.source if parser else email.sender_domain
    version = f"{parser.name}@{parser.version}" if parser else "none"
    prepared: list[repo.NewPosting] = []
    dropped = 0
    applied = 0  # jobs the user has already applied to: nothing to import, not a parse defect
    failed = parser is None
    if parser is not None:
        try:
            body = read_alert(email.raw)
            parsed = parser.parse(body.html, body.text)
            jobs, dropped = list(parsed.jobs), int(parsed.dropped)
            applied = sum(1 for j in jobs if getattr(j, "listed_as", None) == "applied")
            jobs = [j for j in jobs if getattr(j, "listed_as", None) != "applied"]
            prepared = prepare_jobs(jobs, source_name)
            dropped += len(jobs) - len(prepared)
        except Exception:  # EmlError, a parser bug, data of the wrong shape: this email fails
            failed = True
            prepared, dropped, applied = [], 0, 0
    if failed or not (prepared or applied):
        status = "failed"
    else:
        status = "partial" if dropped else "parsed"

    new = duplicate = 0
    with engine.begin() as conn:
        alert_id = repo.insert_alert_email(
            conn,
            message_id=email.message_id,
            source=source_name,
            received_at=email.received_at,
            parse_status=status,
            job_count=len(prepared),
            parser_version=version,
            raw_file_key=key,
            run_id=run_id,
        )
        for posting in prepared:
            existing = repo.find_duplicate(
                conn,
                source=posting.source,
                source_job_id=posting.source_job_id,
                url=posting.url,
                dedupe_key=posting.dedupe_key,
                cross_source_key=not posting.dedupe_key.startswith("nokey:"),
            )
            if existing is None:
                repo.insert_posting(conn, replace(posting, alert_email_id=alert_id))
                new += 1
            else:
                repo.bump_seen(conn, existing)
                duplicate += 1

    tally.emails += 1
    tally.new_jobs += new
    tally.duplicate_jobs += duplicate
    tally.dropped_jobs += dropped + applied
    counter = tally.source(source_name)
    counter["emails"] += 1
    counter[status] += 1
    counter["jobs"] += len(prepared)
    counter["new_jobs"] += new
    counter["duplicate_jobs"] += duplicate
    counter["dropped_jobs"] += dropped + applied
    if applied:
        counter["already_applied"] += applied


def prepare_jobs(jobs: Sequence[AlertJob], source_name: str) -> list[repo.NewPosting]:
    """Normalise what the parser returned; entries without a usable link, company or title
    are left out (the email then counts as partial)."""
    prepared = []
    for job in jobs:
        try:
            posting = _prepare_one(job, source_name)
        except Exception:  # wrong types from a parser (None, numbers ...): drop this entry only
            continue
        if posting is not None:
            prepared.append(posting)
    return prepared


def _prepare_one(job: AlertJob, source_name: str) -> repo.NewPosting | None:
    """One parsed entry as a posting, or None if it is unusable (wrong types, an empty title or
    company, a link that is not a link)."""
    if not isinstance(job, AlertJob):
        return None
    if not all(isinstance(v, str) for v in (job.title, job.company, job.url)):
        return None
    if not all(
        v is None or isinstance(v, str) for v in (job.location, job.salary_text, job.snippet)
    ):
        return None
    title = _clean(job.title)
    company = _clean(job.company)
    if not title or not company:
        return None
    try:
        link = normalize_job_url(job.url)
    except InvalidJobUrlError:
        return None
    # An id belongs to the site that issued it: a LinkedIn id found in an Indeed email would
    # collide with nothing and mean nothing.
    job_id = link.job_id if link.source == source_name else None
    key = (
        dedupe_key(company, title)
        or "nokey:"
        + hashlib.sha1(  # noqa: S324
            f"{source_name}|{job_id or link.url}".encode()
        ).hexdigest()
    )
    return repo.NewPosting(
        source=source_name,
        source_job_id=job_id,
        url=link.url,
        company=company,
        title=title,
        location=_clean(job.location) or None,
        salary_text=_clean(job.salary_text) or None,
        snippet=_clean(job.snippet, limit=2000) or None,
        dedupe_key=key,
        alert_email_id=0,  # set when the alert row exists
    )


def _clean(value: str | None, *, limit: int = MAX_FIELD_CHARS) -> str:
    if not value:
        return ""
    return _SPACES.sub(" ", value.replace("\x00", " ")).strip()[:limit]


def _failure_alert(engine: Engine, settings: Settings, started: datetime) -> dict[str, Any] | None:
    """The day's parse failure rate (calendar day in the configured timezone, all runs of
    that day); an alert dict when it is above the threshold."""
    tz = ZoneInfo(settings.timezone)
    local = started.astimezone(tz)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = (day_start.replace(tzinfo=None) + timedelta(days=1)).replace(tzinfo=tz)
    with engine.connect() as conn:
        failed, total = repo.parse_counts_between(conn, day_start, day_end)
    if total == 0 or failed / total <= FAILURE_ALERT_RATE:
        return None
    return {"failed": failed, "total": total, "rate": round(failed / total, 3)}


def _source_stats(
    tally: _Tally, skipped: Counter[tuple[str, str]], alert: dict[str, Any] | None
) -> dict[str, Any]:
    return {
        "sources": {name: dict(counter) for name, counter in sorted(tally.by_source.items())},
        "skipped": _skipped_summary(skipped),
        "parser_alert": alert,
    }


def _skipped_summary(skipped: Counter[tuple[str, str]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for (reason, domain), count in sorted(skipped.items()):
        summary.setdefault(reason, {})[domain] = count
    return summary


def _safe_error(exc: BaseException) -> str:
    """What to store as the run's error: our own messages are safe, others only by type."""
    if isinstance(exc, (GmailError, FileStoreError, IngestAlreadyRunningError)):
        return str(exc)[:300]
    return type(exc).__name__
