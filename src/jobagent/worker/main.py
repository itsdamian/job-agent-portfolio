"""The worker: runs the daily import on a schedule (spec 4.1, plan D5, risks R3 and D14).

APScheduler fires the job every day at ``JOBAGENT_INGEST_TIME`` in ``JOBAGENT_TIMEZONE`` (not
the host's). A laptop that slept through 06:30 still runs the job when it wakes (misfire
grace, coalesced into one run), and at start the worker imports at once if the last success is
more than ``JOBAGENT_INGEST_CATCH_UP_HOURS`` old; a 30-minute check does the same while the
worker runs (a run missed beyond the grace period, e.g. by a sleeping laptop, is otherwise lost).
The job never overlaps itself: in this
process a lock, across processes the import's database advisory lock.
"""

import logging
import signal
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from jobagent.services import daily, embeddings, rules, screening
from jobagent.services.ingest import IngestAlreadyRunningError
from jobagent.settings import (
    Settings,
    SettingsError,
    load_gmail_settings,
    load_llm_settings,
    load_settings,
)

log = logging.getLogger("jobagent.worker")

DAILY_JOB_ID = "daily-ingest"
CATCH_UP_JOB_ID = "catch-up-ingest"
WATCHDOG_JOB_ID = "catch-up-watchdog"
# How often a running worker asks "is the last import too old?". Docker Desktop on a laptop
# freezes containers during sleep, so a 06:30 run missed by more than MISFIRE_GRACE is dropped
# by APScheduler and nothing else would ever notice.
WATCHDOG_INTERVAL = timedelta(minutes=30)
# After the watchdog starts a run it waits this long before starting another (a failing
# import, e.g. an expired Gmail token, must not be retried every 30 minutes).
WATCHDOG_RETRY_AFTER = timedelta(hours=3)
# A run missed by up to this long (machine asleep, worker restarting) still happens.
MISFIRE_GRACE = timedelta(hours=6)


def parse_time(value: str) -> tuple[int, int]:
    """ "06:30" -> (6, 30)."""
    hour, minute = value.split(":")
    return int(hour), int(minute)


def needs_catch_up(last_success: datetime | None, now: datetime, hours: int) -> bool:
    """True when there has never been a successful import, or the last one is more than
    ``hours`` old (exactly ``hours`` old is still fresh)."""
    return last_success is None or now - last_success > timedelta(hours=hours)


class GuardedRun:
    """Runs the daily job at most once at a time and never lets it kill the worker."""

    def __init__(self, run: Callable[[str], object]) -> None:
        self._run = run
        self._lock = threading.Lock()

    def __call__(self, trigger: str = "scheduled") -> bool:
        """True if a run happened, False if it was skipped or failed."""
        if not self._lock.acquire(blocking=False):
            log.info("a daily run is already in progress here; skipping this one")
            return False
        try:
            self._run(trigger)
        except IngestAlreadyRunningError:
            log.info("another import is running; skipping this one")
            return False
        except Exception as exc:  # the worker must outlive any single run
            # Errors listed in SAFE_ERRORS carry messages without tokens or mail content;
            # anything else is named by its type only.
            detail = f" ({exc})" if isinstance(exc, daily.SAFE_ERRORS) else ""
            log.error("daily run failed: %s%s", type(exc).__name__, detail)
            return False
        finally:
            self._lock.release()
        return True


class Watchdog:
    """Periodic check: start an import when the last success is stale (and we did not just try)."""

    def __init__(
        self,
        run: Callable[[str], object],
        last_success: Callable[[], datetime | None],
        *,
        hours: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        retry_after: timedelta = WATCHDOG_RETRY_AFTER,
    ) -> None:
        self._run = run
        self._last_success = last_success
        self._hours = hours
        self._clock = clock
        self._retry_after = retry_after
        self._last_attempt: datetime | None = None

    def __call__(self) -> bool:
        """True if an import was started by this check."""
        now = self._clock()
        try:
            last = self._last_success()
        except Exception as exc:  # a database hiccup must not stop the checks
            log.error("catch-up check could not read the last import: %s", type(exc).__name__)
            return False
        if not needs_catch_up(last, now, self._hours):
            return False
        if self._last_attempt is not None and now - self._last_attempt < self._retry_after:
            return False
        self._last_attempt = now
        log.info("last successful import: %s; importing now to catch up", last or "never")
        self._run("scheduled")
        return True


def add_watchdog(scheduler: BlockingScheduler, watchdog: Callable[[], object]) -> None:
    """Run ``watchdog`` every 30 minutes, never two at once."""
    scheduler.add_job(
        watchdog,
        IntervalTrigger(seconds=int(WATCHDOG_INTERVAL.total_seconds())),
        id=WATCHDOG_JOB_ID,
        name="catch-up check",
        coalesce=True,
        max_instances=1,
        replace_existing=True,
    )


def build_scheduler(settings: Settings, job: Callable[[str], object]) -> BlockingScheduler:
    """A scheduler (not started) with the daily job in the configured timezone."""
    tz = ZoneInfo(settings.timezone)
    hour, minute = parse_time(settings.ingest_time)
    scheduler = BlockingScheduler(timezone=tz)
    scheduler.add_job(
        job,
        CronTrigger(hour=hour, minute=minute, timezone=tz),
        args=["scheduled"],
        id=DAILY_JOB_ID,
        name="import job alerts",
        misfire_grace_time=int(MISFIRE_GRACE.total_seconds()),
        coalesce=True,
        max_instances=1,
        replace_existing=True,
    )
    return scheduler


def plan_catch_up(
    scheduler: BlockingScheduler,
    job: Callable[[str], object],
    *,
    last_success: datetime | None,
    now: datetime,
    hours: int,
) -> bool:
    """Add a one-off run for the moment the scheduler starts if the last success is stale."""
    if not needs_catch_up(last_success, now, hours):
        return False
    if any(job.id == CATCH_UP_JOB_ID for job in scheduler.get_jobs()):
        return True  # before start() APScheduler keeps pending jobs in a list, not by id
    scheduler.add_job(
        job,
        DateTrigger(run_date=now, timezone=now.tzinfo or UTC),
        args=["scheduled"],
        id=CATCH_UP_JOB_ID,
        name="catch-up import",
        misfire_grace_time=int(MISFIRE_GRACE.total_seconds()),
        max_instances=1,
        replace_existing=True,
    )
    return True


def next_run(settings: Settings, now: datetime) -> datetime:
    """When the daily job fires next after ``now`` (aware)."""
    tz = ZoneInfo(settings.timezone)
    hour, minute = parse_time(settings.ingest_time)
    trigger = CronTrigger(hour=hour, minute=minute, timezone=tz)
    # strictly after ``now``: at exactly 06:30:00 the job is firing, so the next one is tomorrow
    fire = trigger.get_next_fire_time(None, now.astimezone(tz) + timedelta(microseconds=1))
    assert fire is not None
    return fire


def main() -> None:
    """Entry point of the worker container: ``python -m jobagent.worker``."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        settings = load_settings()
        llm_settings = load_llm_settings()
        gmail_settings = load_gmail_settings()
    except SettingsError as exc:
        log.error("%s", exc)
        raise SystemExit(1) from None
    missing_key = screening.missing_key_variable(llm_settings)
    if missing_key:
        log.warning("未設定 %s，初篩理由使用模板", missing_key)
    deps = daily.build_daily_deps(settings, llm_settings, gmail_settings)
    try:
        rules.ensure_rules_for(settings)  # a rule without its function stops the start
    except rules.UnknownRuleFunctionError as exc:
        log.error("%s", exc)
        raise SystemExit(1) from None
    embeddings.warn_on_mismatch(settings)
    job = GuardedRun(lambda trigger: daily.run_daily(settings, llm_settings, deps, trigger=trigger))
    scheduler = build_scheduler(settings, job)
    add_watchdog(
        scheduler,
        Watchdog(
            job,
            lambda: daily.last_successful_import(settings),
            hours=settings.ingest_catch_up_hours,
        ),
    )
    now = datetime.now(UTC)
    last = daily.last_successful_import(settings)
    if plan_catch_up(
        scheduler, job, last_success=last, now=now, hours=settings.ingest_catch_up_hours
    ):
        log.info("last successful import: %s; importing now to catch up", last or "never")
    log.info(
        "worker started; daily import at %s %s, next run %s",
        settings.ingest_time,
        settings.timezone,
        next_run(settings, now).isoformat(),
    )
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=False))
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("worker stopped")
