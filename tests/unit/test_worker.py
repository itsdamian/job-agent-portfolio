"""The worker's schedule and rules, with fixed times and no sleeping."""

import logging
import threading
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jobagent.ingest.gmail import GmailAuthError
from jobagent.retrieval.embedder import EmbedderError
from jobagent.services import daily
from jobagent.services.ingest import IngestAlreadyRunningError
from jobagent.settings import Settings
from jobagent.worker import main as worker
from jobagent.worker.main import (
    CATCH_UP_JOB_ID,
    DAILY_JOB_ID,
    WATCHDOG_JOB_ID,
    GuardedRun,
    Watchdog,
    add_watchdog,
    build_scheduler,
    needs_catch_up,
    next_run,
    parse_time,
    plan_catch_up,
)

DB = "postgresql+psycopg://u:p@db:5432/x"
TAIPEI = ZoneInfo("Asia/Taipei")


def settings(**kw) -> Settings:
    return Settings(database_url=DB, **kw)


def at(year, month, day, hour=0, minute=0, tz=TAIPEI) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=tz)


def noop(trigger: str) -> None:
    return None


# --- the schedule ----------


def test_the_daily_job_is_at_0630_in_the_configured_timezone_by_default():
    scheduler = build_scheduler(settings(), noop)

    job = scheduler.get_job(DAILY_JOB_ID)
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert (fields["hour"], fields["minute"]) == ("6", "30")
    assert str(job.trigger.timezone) == "Asia/Taipei"
    assert list(job.args) == ["scheduled"]


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (at(2026, 10, 14, 5, 0), at(2026, 10, 14, 6, 30)),
        (at(2026, 10, 14, 6, 29), at(2026, 10, 14, 6, 30)),
        (at(2026, 10, 14, 6, 30), at(2026, 10, 15, 6, 30)),  # fired exactly now: tomorrow
        (at(2026, 10, 14, 7, 0), at(2026, 10, 15, 6, 30)),
        (at(2026, 12, 31, 23, 59), at(2027, 1, 1, 6, 30)),
    ],
)
def test_next_run_is_the_next_0630_local(now, expected):
    assert next_run(settings(), now) == expected


def test_next_run_does_not_depend_on_the_zone_the_clock_is_expressed_in():
    utc_now = at(2026, 10, 13, 22, 0, tz=UTC)  # 06:00 in Taipei

    assert next_run(settings(), utc_now) == at(2026, 10, 14, 6, 30)


def test_the_time_is_local_to_the_configured_timezone_across_a_dst_change():
    ny = ZoneInfo("America/New_York")
    config = settings(timezone="America/New_York")

    before = next_run(config, at(2026, 11, 1, 0, 0, tz=ny))  # the night DST ends
    after = next_run(config, at(2026, 11, 1, 7, 0, tz=ny))

    assert before == at(2026, 11, 1, 6, 30, tz=ny)
    assert after == at(2026, 11, 2, 6, 30, tz=ny)
    assert after.utcoffset() == timedelta(hours=-5) and before.utcoffset() == timedelta(hours=-5)


def test_the_time_is_configurable():
    config = settings(ingest_time="07:05")
    scheduler = build_scheduler(config, noop)

    fields = {f.name: str(f) for f in scheduler.get_job(DAILY_JOB_ID).trigger.fields}
    assert (fields["hour"], fields["minute"]) == ("7", "5")
    assert next_run(config, at(2026, 10, 14, 7, 0)) == at(2026, 10, 14, 7, 5)


def test_a_missed_run_still_happens_and_missed_runs_merge_into_one():
    job = build_scheduler(settings(), noop).get_job(DAILY_JOB_ID)

    assert job.misfire_grace_time == 6 * 3600  # asleep at 06:30, awake by 12:30: it runs
    assert job.coalesce is True  # three missed days make one run, not three
    assert job.max_instances == 1


def test_the_scheduler_itself_uses_the_configured_timezone_not_the_hosts():
    scheduler = build_scheduler(settings(timezone="UTC"), noop)

    assert str(scheduler.timezone) == "UTC"


@pytest.mark.parametrize("value", ["6:30", "24:00", "06:60", "0630", "", "06:30pm", "noon"])
def test_a_bad_time_is_refused_by_the_settings(value):
    with pytest.raises(ValueError, match="HH:MM"):
        settings(ingest_time=value)


def test_parse_time():
    assert parse_time("06:30") == (6, 30)
    assert parse_time("23:59") == (23, 59)
    assert parse_time("00:00") == (0, 0)


# --- catching up at start ----------

NOW = at(2026, 10, 14, 9, 0)


@pytest.mark.parametrize(
    ("age_hours", "stale"),
    [
        (0, False),
        (3, False),
        (19.99, False),
        (20, False),  # exactly 20 hours is not "more than 20"
        (20.01, True),
        (26, True),
        (24 * 7, True),
    ],
)
def test_catch_up_when_the_last_success_is_more_than_20_hours_old(age_hours, stale):
    last = NOW - timedelta(hours=age_hours)

    assert needs_catch_up(last, NOW, 20) is stale


def test_catch_up_when_there_has_never_been_a_success():
    assert needs_catch_up(None, NOW, 20) is True


def test_the_threshold_is_configurable():
    assert needs_catch_up(NOW - timedelta(hours=5), NOW, 4) is True
    assert needs_catch_up(NOW - timedelta(hours=5), NOW, 6) is False


def test_the_clock_zone_does_not_matter_for_the_age():
    last = at(2026, 10, 13, 12, 0, tz=UTC)  # 20:00 Taipei the day before: 13 hours before NOW

    assert needs_catch_up(last, NOW, 20) is False


def test_a_stale_start_schedules_one_immediate_run_and_keeps_the_daily_job():
    scheduler = build_scheduler(settings(), noop)

    added = plan_catch_up(
        scheduler, noop, last_success=NOW - timedelta(hours=30), now=NOW, hours=20
    )

    assert added is True
    ids = {job.id for job in scheduler.get_jobs()}
    assert ids == {DAILY_JOB_ID, CATCH_UP_JOB_ID}
    catch_up = scheduler.get_job(CATCH_UP_JOB_ID)
    assert catch_up.trigger.run_date == NOW
    assert list(catch_up.args) == ["scheduled"]


def test_a_fresh_start_adds_nothing():
    scheduler = build_scheduler(settings(), noop)

    fresh = NOW - timedelta(hours=2)
    added = plan_catch_up(scheduler, noop, last_success=fresh, now=NOW, hours=20)

    assert added is False
    assert {job.id for job in scheduler.get_jobs()} == {DAILY_JOB_ID}


def test_planning_twice_does_not_add_two_catch_ups():
    scheduler = build_scheduler(settings(), noop)

    plan_catch_up(scheduler, noop, last_success=None, now=NOW, hours=20)
    plan_catch_up(scheduler, noop, last_success=None, now=NOW, hours=20)

    assert [job.id for job in scheduler.get_jobs()].count(CATCH_UP_JOB_ID) == 1


# --- runs never overlap and never kill the worker ----------


def test_a_run_happens_and_reports_it():
    seen = []
    runner = GuardedRun(lambda trigger: seen.append(trigger))

    assert runner("scheduled") is True and seen == ["scheduled"]


def test_a_second_trigger_while_one_runs_is_skipped_not_queued():
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow(trigger):
        calls.append(trigger)
        entered.set()
        assert release.wait(10)

    runner = GuardedRun(slow)
    first = threading.Thread(target=runner, args=("scheduled",))
    first.start()
    assert entered.wait(10)

    assert runner("scheduled") is False  # the catch-up and the 06:30 job cannot both run
    release.set()
    first.join(10)

    assert calls == ["scheduled"]
    assert runner("scheduled") is True  # and the guard is free again afterwards
    assert calls == ["scheduled", "scheduled"]


def test_another_process_holding_the_import_lock_is_a_quiet_skip(caplog):
    def locked(trigger):
        raise IngestAlreadyRunningError("another import is already running")

    with caplog.at_level(logging.INFO, logger="jobagent.worker"):
        assert GuardedRun(locked)("scheduled") is False

    assert "another import is running" in caplog.text


def test_a_failing_run_is_logged_and_the_worker_goes_on(caplog):
    attempts = []

    def flaky(trigger):
        attempts.append(trigger)
        if len(attempts) == 1:
            raise GmailAuthError("the Gmail token was refused; run `jobagent gmail auth`")

    runner = GuardedRun(flaky)
    with caplog.at_level(logging.ERROR, logger="jobagent.worker"):
        assert runner("scheduled") is False
        assert runner("scheduled") is True

    assert "GmailAuthError (the Gmail token was refused; run `jobagent gmail auth`)" in caplog.text


def test_unexpected_errors_are_logged_by_type_only(caplog):
    def leaky(trigger):
        raise RuntimeError("SECRET token abc123 from the mail")

    with caplog.at_level(logging.ERROR, logger="jobagent.worker"):
        assert GuardedRun(leaky)("scheduled") is False

    assert "RuntimeError" in caplog.text and "SECRET" not in caplog.text


def test_embedder_errors_are_logged_by_type_only(caplog):
    # the embedder's error detail may echo posting content from the server's response
    def failing(trigger):
        raise EmbedderError("server said: <posting text that must not be logged>")

    assert not isinstance(EmbedderError("x"), daily.SAFE_ERRORS)
    with caplog.at_level(logging.ERROR, logger="jobagent.worker"):
        assert GuardedRun(failing)("scheduled") is False

    assert "EmbedderError" in caplog.text and "posting text" not in caplog.text


def test_the_lock_is_released_after_a_failure():
    runner = GuardedRun(lambda trigger: (_ for _ in ()).throw(RuntimeError("x")))

    assert runner("scheduled") is False
    assert runner("scheduled") is False  # not "already running": it ran (and failed) again


def test_the_entry_point_module_exists():
    assert callable(worker.main)
    import importlib.util

    assert importlib.util.find_spec("jobagent.worker.__main__") is not None


# --- the real scheduler honours the grace period ----------
# These two use the real clock but only with offsets of hours, so they cannot flake.


def _run_scheduler_for_a_moment(scheduler, fired: threading.Event) -> None:
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    fired.wait(2)
    scheduler.shutdown(wait=False)
    thread.join(5)


# Shutting the scheduler down while it removes the one-off job it just ran can raise inside its
# own thread; that is the test's teardown racing the scheduler, not a failure of the code.
_TEARDOWN_RACE = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")


@_TEARDOWN_RACE
def test_a_run_missed_by_three_hours_still_fires_when_the_worker_starts():
    fired = threading.Event()
    scheduler = build_scheduler(settings(), noop)
    job = GuardedRun(lambda trigger: fired.set())
    scheduler.remove_job(DAILY_JOB_ID)
    plan_catch_up(
        scheduler, job, last_success=None, now=datetime.now(UTC) - timedelta(hours=3), hours=20
    )

    _run_scheduler_for_a_moment(scheduler, fired)

    assert fired.is_set()


@_TEARDOWN_RACE
def test_a_run_missed_by_more_than_the_grace_period_is_dropped():
    fired = threading.Event()
    scheduler = build_scheduler(settings(), noop)
    job = GuardedRun(lambda trigger: fired.set())
    scheduler.remove_job(DAILY_JOB_ID)
    plan_catch_up(
        scheduler, job, last_success=None, now=datetime.now(UTC) - timedelta(hours=7), hours=20
    )

    _run_scheduler_for_a_moment(scheduler, fired)

    assert not fired.is_set()


# --- the 30-minute catch-up check (a sleeping laptop can drop the 06:30 run) ----------


def make_watchdog(last_success, clock, calls, **kw) -> Watchdog:
    return Watchdog(
        lambda trigger: calls.append(trigger), lambda: last_success[0], hours=20, clock=clock, **kw
    )


def test_the_check_runs_every_30_minutes_without_overlapping_itself():
    scheduler = build_scheduler(settings(), noop)

    add_watchdog(scheduler, lambda: None)

    job = scheduler.get_job(WATCHDOG_JOB_ID)
    assert job.trigger.interval == timedelta(minutes=30)
    assert job.max_instances == 1 and job.coalesce is True
    assert {j.id for j in scheduler.get_jobs()} == {DAILY_JOB_ID, WATCHDOG_JOB_ID}


def test_waking_after_the_grace_period_catches_up_at_the_next_check():
    calls, clock = [], [NOW]
    last = [NOW - timedelta(hours=26)]  # 06:30 was missed by more than the 6 hours of grace
    watchdog = make_watchdog(last, lambda: clock[0], calls)

    assert watchdog() is True
    assert calls == ["scheduled"]


def test_nothing_runs_when_the_last_import_is_fresh():
    calls = []
    watchdog = make_watchdog([NOW - timedelta(hours=2)], lambda: NOW, calls)

    assert watchdog() is False
    assert calls == []


def test_the_threshold_is_exclusive_at_exactly_20_hours():
    calls = []

    assert make_watchdog([NOW - timedelta(hours=20)], lambda: NOW, calls)() is False
    assert make_watchdog([NOW - timedelta(hours=20, seconds=1)], lambda: NOW, calls)() is True


def test_no_import_ever_means_catch_up():
    calls = []

    assert make_watchdog([None], lambda: NOW, calls)() is True


def test_a_run_that_succeeded_stops_the_checks_from_running_again():
    calls, clock, last = [], [NOW], [None]
    watchdog = make_watchdog(last, lambda: clock[0], calls)

    assert watchdog() is True
    last[0] = clock[0]  # the import recorded its success
    clock[0] += timedelta(minutes=30)

    assert watchdog() is False
    assert calls == ["scheduled"]


def test_a_failing_import_is_not_retried_every_30_minutes():
    calls, clock = [], [NOW]
    watchdog = make_watchdog([None], lambda: clock[0], calls)  # the success never arrives

    assert watchdog() is True
    clock[0] += timedelta(minutes=30)
    assert watchdog() is False
    clock[0] += timedelta(hours=2, minutes=29)  # 2h59 after the first try
    assert watchdog() is False
    clock[0] += timedelta(minutes=1)  # exactly 3h
    assert watchdog() is True
    assert len(calls) == 2


def test_an_unreadable_last_import_is_logged_by_type_and_does_not_raise(caplog):
    calls = []

    def broken():
        raise RuntimeError("postgresql://user:secret@db/x refused")

    watchdog = Watchdog(lambda t: calls.append(t), broken, hours=20, clock=lambda: NOW)
    with caplog.at_level(logging.ERROR, logger="jobagent.worker"):
        assert watchdog() is False

    assert calls == []
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_the_check_goes_through_the_guard_so_it_cannot_overlap_the_daily_run():
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow(trigger):
        calls.append(trigger)
        entered.set()
        assert release.wait(10)

    guard = GuardedRun(slow)
    first = threading.Thread(target=guard, args=("scheduled",))
    first.start()
    assert entered.wait(10)

    watchdog = Watchdog(guard, lambda: None, hours=20, clock=lambda: NOW)
    assert watchdog() is True  # it tried; the guard skipped the run itself
    release.set()
    first.join(10)

    assert calls == ["scheduled"]


def test_the_worker_says_once_at_start_that_reasons_use_templates_without_a_key(
    monkeypatch, caplog
):
    from jobagent.settings import LLMSettings

    monkeypatch.setattr(worker, "load_settings", lambda: settings())
    monkeypatch.setattr(worker, "load_llm_settings", lambda: LLMSettings(anthropic_api_key=None))
    monkeypatch.setattr(worker, "load_gmail_settings", lambda: object())
    monkeypatch.setattr(worker.daily, "build_daily_deps", lambda *args: object())
    monkeypatch.setattr(worker.rules, "ensure_rules_for", lambda settings: None)

    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    monkeypatch.setattr(worker, "build_scheduler", stop)

    with caplog.at_level(logging.WARNING, logger="jobagent.worker"), pytest.raises(Stop):
        worker.main()

    assert caplog.text.count("未設定 ANTHROPIC_API_KEY，初篩理由使用模板") == 1


def test_the_worker_is_silent_about_keys_when_one_is_set(monkeypatch, caplog):
    from jobagent.settings import LLMSettings

    monkeypatch.setattr(worker, "load_settings", lambda: settings())
    monkeypatch.setattr(
        worker, "load_llm_settings", lambda: LLMSettings(anthropic_api_key="sk-test-not-real")
    )
    monkeypatch.setattr(worker, "load_gmail_settings", lambda: object())
    monkeypatch.setattr(worker.daily, "build_daily_deps", lambda *args: object())
    monkeypatch.setattr(worker.rules, "ensure_rules_for", lambda settings: None)

    class Stop(Exception):
        pass

    monkeypatch.setattr(worker, "build_scheduler", lambda *a, **k: (_ for _ in ()).throw(Stop()))

    with caplog.at_level(logging.WARNING, logger="jobagent.worker"), pytest.raises(Stop):
        worker.main()

    assert "未設定" not in caplog.text
