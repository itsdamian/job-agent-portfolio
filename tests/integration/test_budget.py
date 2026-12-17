"""The daily budget guard against a real database, including the race it exists to prevent."""

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from jobagent.core.pricing import PriceTable
from jobagent.services import budget, database
from jobagent.settings import LLMSettings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

TZ = "Asia/Taipei"
# 2026-12-10 12:00 in Taipei (UTC+8)
NOW = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
D = Decimal


@pytest.fixture(scope="module")
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)  # NullPool: every thread gets its own connection
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE budget_reservation, llm_call"))
    engine.dispose()


def llm(budget_usd="3", confirm_after=3) -> LLMSettings:
    return LLMSettings(daily_llm_budget_usd=D(budget_usd), prepare_confirm_after=confirm_after)


def spend(engine, usd: str, *, at: datetime = NOW, status="ok") -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO llm_call (at, purpose, model, input_tokens, output_tokens, "
                "cost_usd, status) VALUES (:at, 'x', 'm', 1, 1, :c, :s)"
            ),
            {"at": at, "c": D(usd), "s": status},
        )


def try_reserve(engine, settings, estimate="0.5", *, confirm=False, now=NOW, posting_id=None):
    return budget.reserve(
        engine, settings, estimate_usd=D(estimate), posting_id=posting_id, confirm=confirm,
        now=now, timezone=TZ,
    )  # fmt: skip


def test_a_run_inside_the_budget_is_allowed_and_its_estimate_is_set_aside(engine):
    decision = try_reserve(engine, llm(), "0.5")

    assert decision.outcome == "ok" and decision.reservation_id is not None
    usage = budget.usage_today(engine, llm(), now=NOW, timezone=TZ)
    assert usage.reserved_usd == D("0.5") and usage.runs_started == 1
    assert usage.remaining_usd == D("2.5")


def test_the_budget_is_a_hard_cap_that_confirm_does_not_raise(engine):
    spend(engine, "2.8")

    refused = try_reserve(engine, llm("3"), "0.5", confirm=True)

    assert refused.outcome == "over_budget" and refused.reservation_id is None
    assert refused.usage.spent_usd == D("2.8")
    assert budget.usage_today(engine, llm("3"), now=NOW, timezone=TZ).reserved_usd == 0


def test_a_budget_of_zero_refuses_everything(engine):
    assert try_reserve(engine, llm("0"), "0.000001").outcome == "over_budget"


def test_failed_calls_count_against_the_budget(engine):
    spend(engine, "2.9", status="failed")

    assert try_reserve(engine, llm("3"), "0.5").outcome == "over_budget"


def test_a_run_that_exactly_fits_is_allowed(engine):
    spend(engine, "2.5")

    assert try_reserve(engine, llm("3"), "0.5").outcome == "ok"


def test_after_n_runs_the_next_one_needs_confirmation_and_confirm_lets_it_through(engine):
    settings = llm(confirm_after=2)
    assert try_reserve(engine, settings, "0.1").outcome == "ok"
    assert try_reserve(engine, settings, "0.1").outcome == "ok"

    third = try_reserve(engine, settings, "0.1")
    confirmed = try_reserve(engine, settings, "0.1", confirm=True)

    assert third.outcome == "needs_confirmation" and third.reservation_id is None
    assert third.usage.runs_started == 2
    assert confirmed.outcome == "ok"
    assert budget.usage_today(engine, settings, now=NOW, timezone=TZ).runs_started == 3


def test_needing_confirmation_reserves_nothing(engine):
    settings = llm(confirm_after=0)

    decision = try_reserve(engine, settings, "0.1")

    assert decision.outcome == "needs_confirmation"
    assert budget.usage_today(engine, settings, now=NOW, timezone=TZ).reserved_usd == 0


def test_over_budget_wins_over_needs_confirmation(engine):
    assert try_reserve(engine, llm("0.05", confirm_after=0), "0.1").outcome == "over_budget"


def test_releasing_frees_the_money_but_the_run_still_counts_as_started(engine):
    settings = llm()
    decision = try_reserve(engine, settings, "2.0")
    assert try_reserve(engine, settings, "2.0").outcome == "over_budget"

    budget.release(engine, decision.reservation_id, now=NOW)
    budget.release(engine, decision.reservation_id, now=NOW)  # twice is harmless

    usage = budget.usage_today(engine, settings, now=NOW, timezone=TZ)
    assert usage.reserved_usd == 0 and usage.runs_started == 1
    assert try_reserve(engine, settings, "2.0").outcome == "ok"


def test_only_todays_spend_reservations_and_runs_count_in_the_local_time_zone(engine):
    yesterday = NOW - timedelta(days=1)
    spend(engine, "2.9", at=yesterday)
    try_reserve(engine, llm(), "2.9", now=yesterday)
    # 15:59 UTC on the 9th is 23:59 in Taipei: still yesterday; 16:00 UTC is today's midnight.
    just_before = datetime(2026, 12, 9, 15, 59, tzinfo=UTC)
    spend(engine, "0.7", at=just_before)
    midnight = datetime(2026, 12, 9, 16, 0, tzinfo=UTC)
    spend(engine, "0.2", at=midnight)

    usage = budget.usage_today(engine, llm(), now=NOW, timezone=TZ)

    assert usage.spent_usd == D("0.2")
    assert usage.reserved_usd == 0 and usage.runs_started == 0
    assert usage.day_start == midnight


def test_when_only_one_fits_exactly_one_of_many_simultaneous_requests_gets_it(engine):
    """The race the advisory lock exists for: without it every thread reads the same
    "nothing reserved yet" and all of them pass."""
    settings = llm("1.0", confirm_after=100)
    spend(engine, "0.5")  # 0.5 left: room for exactly one 0.4 estimate
    barrier = threading.Barrier(8)
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        decision = try_reserve(engine, settings, "0.4")
        with lock:
            outcomes.append(decision.outcome)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert sorted(outcomes) == ["ok"] + ["over_budget"] * 7
    assert budget.usage_today(engine, settings, now=NOW, timezone=TZ).reserved_usd == D("0.4")


def test_simultaneous_requests_cannot_slip_past_the_confirmation_count(engine):
    settings = llm("100", confirm_after=2)
    barrier = threading.Barrier(6)
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        decision = try_reserve(engine, settings, "0.1")
        with lock:
            outcomes.append(decision.outcome)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert sorted(outcomes) == ["needs_confirmation"] * 4 + ["ok"] * 2


# --- the estimate (pure) -----------------------------------------------------------------------


def test_the_estimate_is_the_worst_case_over_every_step_at_the_configured_prices():
    prices = PriceTable()
    settings = LLMSettings(main_model="claude-sonnet-5-5", judge_model="claude-opus-5-5")
    steps = (
        budget.Step("a", "main", 1_000_000, 0, 1),  # $2 at sonnet-5-5
        budget.Step("b", "judge", 0, 1_000_000, 2),  # 2 calls x $20 at opus-5-5
    )

    assert budget.estimate_prepare(prices, settings, steps) == D("42.000000")


def test_the_default_estimate_is_positive_and_follows_the_main_model():
    prices = PriceTable()
    sonnet = budget.estimate_prepare(prices, LLMSettings(main_model="claude-sonnet-5-5"))
    opus = budget.estimate_prepare(prices, LLMSettings(main_model="claude-opus-5-5"))

    assert 0 < sonnet < opus


def test_an_unusable_judge_setting_still_gives_an_estimate():
    settings = LLMSettings(main_model="claude-sonnet-5-5", judge_model="claude-sonnet-5-5")

    assert budget.estimate_prepare(PriceTable(), settings) > 0


def test_day_window_is_local_midnight_to_local_midnight():
    start, end = budget.day_window(NOW, TZ)

    assert (start.isoformat(), end.isoformat()) == (
        "2026-12-10T00:00:00+08:00",
        "2026-12-11T00:00:00+08:00",
    )


def test_day_window_has_23_hours_on_a_spring_forward_day():
    now = datetime(2026, 3, 8, 15, 0, tzinfo=UTC)  # US DST starts on 2026-03-08

    start, end = budget.day_window(now, "America/New_York")

    # Subtracting two datetimes of the same zone ignores the offset change, so compare in UTC.
    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(hours=23)


def test_a_reservation_nobody_released_stops_holding_money_after_two_hours(engine):
    settings = llm("3")
    try_reserve(engine, settings, "2.0", now=NOW - timedelta(hours=1, minutes=59))
    assert budget.usage_today(engine, settings, now=NOW, timezone=TZ).reserved_usd == D("2.0")

    later = NOW + timedelta(minutes=2)  # now it is 2h01m old: a crashed run, not a running one
    assert budget.usage_today(engine, settings, now=later, timezone=TZ).reserved_usd == 0
    assert try_reserve(engine, settings, "2.0", now=later).outcome == "ok"


def test_a_run_that_straddles_local_midnight_keeps_its_hold(engine):
    settings = llm("3")
    before_midnight = datetime(2026, 12, 9, 15, 50, tzinfo=UTC)  # 23:50 in Taipei
    try_reserve(engine, settings, "2.0", now=before_midnight)

    after_midnight = datetime(2026, 12, 9, 16, 10, tzinfo=UTC)  # 00:10 the next day
    usage = budget.usage_today(engine, settings, now=after_midnight, timezone=TZ)

    assert usage.reserved_usd == D("2.0")
    assert usage.runs_started == 0  # but it counts as yesterday's run


def test_the_database_refuses_a_negative_reservation(engine):
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError) as caught, engine.begin() as conn:
        conn.execute(text("INSERT INTO budget_reservation (amount_usd) VALUES (-0.01)"))

    assert "ck_budget_reservation_amount_nonneg" in str(caught.value)


def test_deleting_a_posting_keeps_its_reservation_rows(engine):
    with engine.begin() as conn:
        posting_id = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key) "
                "VALUES ('manual', 'A', 'B', 'a|b') RETURNING id"
            )
        ).scalar_one()
    decision = try_reserve(engine, llm(), "0.1", posting_id=posting_id)

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM job_posting WHERE id = :i"), {"i": posting_id})

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT posting_id FROM budget_reservation WHERE id = :i"),
            {"i": decision.reservation_id},
        ).one()
    assert row.posting_id is None


def test_check_forecasts_reserve_without_writing(engine):
    settings = llm("1", confirm_after=1)
    outcome, usage = budget.check(engine, settings, estimate_usd=D("0.5"), now=NOW, timezone="UTC")
    assert outcome == "ok" and usage.runs_started == 0
    assert try_reserve(engine, settings, "0.5").outcome == "ok"
    # now a run has started: the forecast changes, and it still reserves nothing itself
    outcome, usage = budget.check(engine, settings, estimate_usd=D("0.1"), now=NOW, timezone="UTC")
    assert outcome == "needs_confirmation" and usage.runs_started == 1
    outcome, _ = budget.check(engine, settings, estimate_usd=D("0.6"), now=NOW, timezone="UTC")
    assert outcome == "over_budget"  # 0.5 reserved + 0.6 passes 1.0
    with engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM budget_reservation")).scalar_one()
    assert count == 1


def test_one_posting_counts_once_however_many_reservations_it_makes(engine):
    with engine.begin() as conn:
        pid = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key) "
                "VALUES ('manual', 'A', 'B', 'a|b') RETURNING id"
            )
        ).scalar_one()
    settings = llm("5", confirm_after=1)
    assert try_reserve(engine, settings, "0.1", posting_id=pid).outcome == "ok"
    # the posting is counted: its next reservation (an edit, a rewrite) is not a second run
    assert try_reserve(engine, settings, "0.1", posting_id=pid).outcome == "ok"
    assert budget.usage_today(engine, settings, now=NOW, timezone="UTC").runs_started == 1
    # another posting, and a reservation without one, each are runs of their own
    assert try_reserve(engine, settings, "0.1").outcome == "needs_confirmation"
    assert try_reserve(engine, settings, "0.1", confirm=True).outcome == "ok"
    assert budget.usage_today(engine, settings, now=NOW, timezone="UTC").runs_started == 2
