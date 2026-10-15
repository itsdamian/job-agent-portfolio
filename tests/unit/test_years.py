import random
from datetime import date
from decimal import Decimal

import pytest

from jobagent.core.experience import ExperienceItem
from jobagent.core.years import (
    RECENT_SINCE,
    Period,
    Tenure,
    choose_window,
    compute_tenure,
    covered_months,
    months_to_years,
    periods_from_items,
)

TODAY = date(2026, 10, 14)  # fixed: nothing in these tests reads the clock


def p(start: str, end: str | None = None) -> Period:
    """'2020-01' -> Period; months only."""

    def parse(text: str) -> date:
        year, month = text.split("-")
        return date(int(year), int(month), 1)

    return Period(parse(start), parse(end) if end else None)


def tenure(*periods: Period, as_of: date = TODAY, **kwargs) -> Tenure:
    return compute_tenure(periods, as_of=as_of, **kwargs)


# --- counting months -----------------------------------------------------------------------


def test_no_periods_is_zero():
    assert tenure() == Tenure(0, 0)


def test_a_single_month_counts_as_one():
    assert tenure(p("2020-05", "2020-05")) == Tenure(1, 0)


def test_both_end_months_are_inclusive():
    assert tenure(p("2020-01", "2020-12")).total_months == 12
    assert tenure(p("2020-01", "2021-06")).total_months == 18


def test_days_inside_the_month_are_ignored():
    assert Period(date(2020, 1, 31), date(2020, 3, 1)).start.day == 31
    assert tenure(Period(date(2020, 1, 31), date(2020, 3, 1))).total_months == 3


def test_a_period_ending_in_the_same_month_it_starts_is_valid_but_not_before():
    Period(date(2020, 5, 20), date(2020, 5, 1))  # same month: fine
    with pytest.raises(ValueError, match="before it starts"):
        Period(date(2020, 5, 1), date(2020, 4, 30))


# --- in progress ---------------------------------------------------------------------------


def test_ongoing_period_runs_through_the_month_of_as_of():
    assert tenure(p("2026-01"), as_of=date(2026, 10, 14)).total_months == 10
    assert tenure(p("2026-10"), as_of=date(2026, 10, 1)).total_months == 1
    assert tenure(p("2026-10"), as_of=date(2026, 10, 31)).total_months == 1


def test_ongoing_period_grows_with_as_of():
    assert tenure(p("2025-01"), as_of=date(2025, 12, 5)).total_months == 12
    assert tenure(p("2025-01"), as_of=date(2026, 1, 5)).total_months == 13


def test_end_after_as_of_is_cut_at_as_of():
    assert tenure(p("2026-01", "2027-12"), as_of=date(2026, 3, 9)).total_months == 3


def test_period_starting_after_as_of_counts_nothing():
    assert tenure(p("2027-01"), as_of=date(2026, 12, 31)) == Tenure(0, 0)
    assert tenure(p("2027-01", "2027-06"), as_of=date(2026, 12, 31)) == Tenure(0, 0)


def test_as_of_is_required():
    with pytest.raises(TypeError):
        compute_tenure([p("2020-01", "2020-02")])  # type: ignore[call-arg]


# --- overlaps ------------------------------------------------------------------------------


def test_overlapping_periods_are_counted_once():
    # 2020-01..2021-12 (24) and 2021-06..2022-12 (19) share 2021-06..2021-12 (7): 36 months
    assert tenure(p("2020-01", "2021-12"), p("2021-06", "2022-12")).total_months == 36


def test_a_period_inside_another_adds_nothing():
    assert tenure(p("2019-01", "2022-12"), p("2020-03", "2020-08")).total_months == 48


def test_identical_periods_count_once():
    assert tenure(p("2020-01", "2020-12"), p("2020-01", "2020-12")).total_months == 12


def test_adjacent_periods_have_no_gap_and_no_double_count():
    assert tenure(p("2020-01", "2020-06"), p("2020-07", "2020-12")).total_months == 12


def test_a_gap_is_not_counted():
    assert tenure(p("2020-01", "2020-06"), p("2020-09", "2020-12")).total_months == 10


def test_input_order_does_not_matter():
    periods = [p("2022-01", "2022-06"), p("2019-03", "2020-01"), p("2021-02", "2022-03")]
    assert tenure(*periods) == tenure(*reversed(periods))


def test_ongoing_period_overlapping_a_finished_one():
    # the ongoing job started inside the finished one
    assert tenure(p("2024-01", "2025-12"), p("2025-06"), as_of=date(2026, 6, 1)).total_months == 30


# --- recent years --------------------------------------------------------------------------


def test_recent_since_defaults_to_2024():
    assert RECENT_SINCE == date(2024, 1, 1)


def test_period_across_the_boundary_is_split_by_month():
    # 2023-11..2024-02: four months, of which Jan and Feb 2024 are recent
    assert tenure(p("2023-11", "2024-02")) == Tenure(4, 2)


def test_boundary_month_itself_is_recent_and_the_month_before_is_not():
    assert tenure(p("2024-01", "2024-01")) == Tenure(1, 1)
    assert tenure(p("2023-12", "2023-12")) == Tenure(1, 0)


def test_everything_before_the_boundary_is_not_recent():
    assert tenure(p("2015-01", "2023-12")) == Tenure(108, 0)


def test_ongoing_job_started_before_the_boundary():
    result = tenure(p("2022-01"), as_of=date(2026, 10, 14))
    assert result.total_months == 58 and result.recent_months == 34  # 2024-01..2026-10


def test_overlap_is_not_double_counted_in_recent_months_either():
    result = tenure(p("2024-01", "2025-12"), p("2025-01", "2026-06"), as_of=date(2026, 10, 1))
    assert result == Tenure(30, 30)


def test_custom_recent_window():
    result = tenure(p("2020-01", "2022-12"), recent_since=date(2022, 1, 15))
    assert result == Tenure(36, 12)  # the day of month is ignored


def test_recent_since_after_as_of_means_nothing_is_recent():
    assert (
        tenure(p("2025-01"), as_of=date(2025, 6, 1), recent_since=date(2026, 1, 1)).recent_months
        == 0
    )


def test_recent_never_exceeds_total_even_with_odd_input():
    rng = random.Random(1234)
    for _ in range(200):
        periods = []
        for _ in range(rng.randint(0, 6)):
            start = date(rng.randint(2010, 2027), rng.randint(1, 12), 1)
            end = (
                None
                if rng.random() < 0.3
                else date(start.year + rng.randint(0, 5), rng.randint(1, 12), 1)
            )
            if end is not None and end < start:
                end = start
            periods.append(Period(start, end))
        as_of = date(rng.randint(2018, 2028), rng.randint(1, 12), rng.randint(1, 28))
        result = compute_tenure(periods, as_of=as_of)
        oracle = _oracle(periods, as_of)
        assert result.total_months == len(oracle), (periods, as_of)
        assert result.recent_months == sum(1 for y, m in oracle if (y, m) >= (2024, 1))
        assert result.recent_months <= result.total_months


def _oracle(periods, as_of):
    """Brute force: walk every calendar month of every period."""
    months = set()
    for period in periods:
        y, m = period.start.year, period.start.month
        end = period.end or as_of
        while (y, m) <= (end.year, end.month) and (y, m) <= (as_of.year, as_of.month):
            months.add((y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def test_covered_months_returns_the_month_set():
    assert covered_months([p("2020-11", "2021-02")], as_of=TODAY) == {
        2020 * 12 + 10,
        2020 * 12 + 11,
        2021 * 12,
        2021 * 12 + 1,
    }


# --- years as shown ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("months", "years"),
    [
        (0, "0.0"),
        (1, "0.1"),
        (3, "0.3"),
        (6, "0.5"),
        (12, "1.0"),
        (30, "2.5"),
        (35, "2.9"),
        (36, "3.0"),
        (38, "3.2"),
    ],
)
def test_years_are_shown_with_one_decimal_halves_up(months, years):
    assert months_to_years(months) == Decimal(years)


def test_tenure_exposes_years():
    result = Tenure(total_months=58, recent_months=34)
    assert result.total_years == Decimal("4.8")
    assert result.recent_years == Decimal("2.8")


def test_rounded_recent_years_never_exceed_rounded_total_years():
    for total in range(0, 120):
        for recent in range(0, total + 1):
            assert Tenure(total, recent).recent_years <= Tenure(total, recent).total_years


# --- career window -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("recent_months", "required", "window"),
    [
        (36, 3, "recent_only"),  # exactly at the threshold
        (35, 3, "full_history"),  # one month short
        (37, 3, "recent_only"),
        (30, 2.5, "recent_only"),
        (29, 2.5, "full_history"),
        (12, 1, "recent_only"),
        (11, 1, "full_history"),
        (6, "0.5", "recent_only"),
        (60, 5, "recent_only"),
        (59, 5, "full_history"),
        (0, 3, "full_history"),
        (34, 3.0, "full_history"),
    ],
)
def test_window_by_required_years(recent_months, required, window):
    assert choose_window(recent_months, required) == window


@pytest.mark.parametrize("required", [None, 0, 0.0])
def test_without_a_requirement_any_recent_experience_is_enough(required):
    assert choose_window(1, required) == "recent_only"
    assert choose_window(0, required) == "full_history"


def test_float_requirement_is_compared_exactly():
    # 0.1 + 0.2 style float noise must not tip a decision: 2.4 years is 28.8 months
    assert choose_window(29, 2.4) == "recent_only"
    assert choose_window(28, 2.4) == "full_history"


@pytest.mark.parametrize(("recent", "required"), [(-1, 3), (12, -1), (12, "-0.5")])
def test_negative_inputs_are_rejected(recent, required):
    with pytest.raises(ValueError, match="negative"):
        choose_window(recent, required)


def test_window_from_a_real_tenure():
    result = tenure(p("2021-01", "2022-12"), p("2024-06"), as_of=date(2026, 5, 20))
    assert result == Tenure(24 + 24, 24)
    assert choose_window(result.recent_months, 2) == "recent_only"
    assert choose_window(result.recent_months, 3) == "full_history"


# --- from experience items -----------------------------------------------------------------


def item(**kw) -> ExperienceItem:
    base = {
        "id": "demo-role-one",
        "kind": "role",
        "org": "Demo Co",
        "period_start": "2020-01",
        "period_end": "2021-12",
        "text": "Backend engineer building services.",
        "tags": ["python", "backend"],
    }
    base.update(kw)
    return ExperienceItem.model_validate({k: v for k, v in base.items() if v is not ...})


def test_only_roles_count_by_default():
    items = [
        item(),
        item(id="demo-ach-one", kind="achievement", period_start="2020-03", period_end="2020-04"),
        item(id="demo-skill-one", kind="skill", org=..., period_start=..., period_end=...),
        item(id="demo-edu-one", kind="education", period_start="2010-09", period_end="2014-06"),
    ]
    assert periods_from_items(items) == [Period(date(2020, 1, 1), date(2021, 12, 1))]


def test_kinds_can_be_widened():
    items = [
        item(),
        item(id="demo-proj-one", kind="project", period_start="2022-01", period_end="2022-03"),
    ]

    assert len(periods_from_items(items, kinds={"role", "project"})) == 2


def test_tag_filter_is_case_insensitive_and_any_match():
    items = [
        item(id="demo-role-py", tags=["Python"]),
        item(id="demo-role-go", tags=["go"], period_start="2022-01", period_end="2022-06"),
        item(id="demo-role-php", tags=["php"], period_start="2023-01", period_end="2023-06"),
    ]

    py = periods_from_items(items, tags=["PYTHON"])
    py_go = periods_from_items(items, tags=["python", "Go"])

    assert [x.start.year for x in py] == [2020]
    assert [x.start.year for x in py_go] == [2020, 2022]
    assert periods_from_items(items, tags=[]) == []  # an empty tag list matches nothing


def test_in_progress_roles_are_open_ended():
    items = [item(status="in_progress", period_start="2025-03", period_end=...)]

    (period,) = periods_from_items(items)

    assert period.end is None
    assert compute_tenure([period], as_of=date(2026, 3, 1)).total_months == 13


def test_overlapping_roles_from_items_are_counted_once():
    items = [
        item(id="demo-role-a", period_start="2020-01", period_end="2021-12"),
        item(id="demo-role-b", period_start="2021-07", period_end="2022-06"),
    ]

    assert compute_tenure(periods_from_items(items), as_of=TODAY).total_months == 30


def test_periods_from_items_skip_roles_that_do_not_count_toward_tenure():
    counted = item(id="demo-counted")
    skipped = item(id="demo-skipped", counts_toward_tenure=False)

    assert periods_from_items([counted, skipped]) == [Period(date(2020, 1, 1), date(2021, 12, 1))]
    assert compute_tenure(periods_from_items([skipped]), as_of=TODAY).total_months == 0
    assert len(periods_from_items([skipped], kinds={"role"})) == 0
