"""numbers_grounded compares what a number measures, not only its value (Task 37b)."""

import pytest

from jobagent.core.experience import ExperienceItem
from jobagent.core.validators import Bullet, Context, ResumeDraft
from jobagent.core.validators.numbers import cjk_quantities
from jobagent.core.validators.numbers_grounded import numbers_grounded, quantities
from jobagent.core.validators.units import Measure, key_hint, word_quantities


def source(text, metrics=None, tags=("python",)):
    return ExperienceItem(
        id="src-item",
        kind="achievement",
        org="Example Corp",
        period_start="2022-01",
        text=text,
        tags=list(tags),
        metrics=metrics or {},
    )


def check(bullet, text, metrics=None):
    items = {"src-item": source(text, metrics)}
    draft = ResumeDraft(bullets=(Bullet(text=bullet, source_item_ids=("src-item",)),))
    return numbers_grounded(draft, items, Context())


def blocked(bullet, text, metrics=None):
    return len(check(bullet, text, metrics)) == 1


# --- the fabrications QA found ----------


def test_team_of_three_does_not_ground_three_years():
    text = "Led a team of 3 on the billing service."

    assert blocked("Led the billing service for 3 years.", text, {"team": 3})
    assert not blocked("Led a team of 3 on the billing service.", text, {"team": 3})


def test_thirty_milliseconds_does_not_ground_thirty_percent():
    text = "Cut the p95 latency of the search API to 30 ms."

    assert blocked("Cut the latency of the search API by 30%.", text, {"latency_ms": 30})
    assert not blocked("Cut the p95 latency to 30 ms.", text, {"latency_ms": 30})
    assert not blocked("Cut the p95 latency to 30ms.", text, {"latency_ms": 30})


def test_twelve_engineers_that_the_item_does_not_have_are_caught():
    text = "Led a team of 8 engineers on the billing service."

    assert blocked("Led twelve engineers on the billing service.", text, {"team": 8})
    assert not blocked("Led eight engineers on the billing service.", text, {"team": 8})


def test_a_multiplier_the_item_does_not_state_is_caught():
    text = "Rewrote the importer; throughput grew 2x."

    assert blocked("Rewrote the importer and tripled throughput.", text, {"throughput_x": 2})
    assert not blocked("Rewrote the importer and doubled throughput.", text, {"throughput_x": 2})


# --- value and unit together ----------


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Cut costs by 20%.", "Cut costs by 20 percent."),
        ("Cut costs by twenty percent.", "Cut costs by 20%."),
        ("Worked on it for three years.", "Worked on it for 3 years."),
        ("Worked on it for 3 years.", "Worked on it for three years."),
        ("Shipped it in twenty-five days.", "Shipped it in 25 days."),
        ("Throughput up 3x.", "Throughput tripled."),
        ("Throughput up 3 times.", "Throughput up 3x."),
        ("Throughput up 3倍.", "Throughput up 3x."),
        ("Halved the build time.", "Build time dropped to 0.5x."),
        ("Led a team of five.", "Led a team of 5 engineers."),
        ("Mentored 6 developers.", "Mentored a team of 6."),
        ("Reply time under 2 seconds.", "Reply time under 2s."),
        ("Handled 50 requests per second.", "Handled 50 requests per second."),
    ],
)
def test_the_same_value_for_the_same_kind_of_thing_is_grounded(bullet, text):
    assert check(bullet, text) == []


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Cut costs by 20 days.", "Cut costs by 20%."),
        ("Cut costs by 20%.", "Cut build time by 20 minutes."),
        ("Worked on it for 3 years.", "Worked on it with 3 engineers."),
        ("Worked with 3 engineers.", "Worked on it for 3 years."),
        ("Throughput up 3x.", "Throughput up 3%."),
        ("Handled 50 requests.", "Handled 50 engineers."),
        ("Led five engineers.", "Led 5 services."),
    ],
)
def test_the_same_value_for_another_kind_of_thing_is_not(bullet, text):
    assert check(bullet, text), (bullet, text)


def test_a_plain_count_is_a_kind_of_its_own():
    assert not blocked("Handled 1,000 events a second.", "Handled 1,000 events a second.")
    assert blocked("Handled 1,000 events a second.", "Waited 1,000 ms for events.")


def test_words_that_are_not_figures_are_not_read():
    # "one of", "one service", "ten" without a counted noun are prose
    bullet = "One of the best tools; built one service and fixed ten things in a minute."

    assert check(bullet, "Built a tool.") == []


# --- metrics ----------


def test_a_metric_takes_its_kind_from_the_text_where_the_value_appears():
    text = "Improved checkout conversion by 12 percent."

    assert not blocked("Improved checkout conversion by 12%.", text, {"x": 12})
    assert blocked("Improved checkout conversion by 12 days.", text, {"x": 12})


def test_a_metric_with_a_telling_name_gives_its_kind():
    assert not blocked("Cut latency by 30%.", "Cut latency.", {"latency_cut_pct": 30})
    assert blocked("Cut latency by 30 ms.", "Cut latency.", {"latency_cut_pct": 30})
    assert not blocked("Ran it for 4 years.", "Ran it.", {"tenure_years": 4})
    assert blocked("Led 4 engineers.", "Ran it.", {"tenure_years": 4})


def test_a_metric_that_tells_nothing_matches_any_kind():
    assert not blocked("Cut latency by 30%.", "Cut latency a lot.", {"result": 30})
    assert not blocked("Cut latency by 30 ms.", "Cut latency a lot.", {"result": 30})


def test_the_years_of_the_period_still_count_for_any_kind():
    assert check("Python developer, 2022.", "Built things.") == []


# --- the readers ----------


@pytest.mark.parametrize(
    ("text", "unit"),
    [
        ("30%", "percent"),
        ("30 percent", "percent"),
        ("300ms", "time"),
        ("300 ms", "time"),
        ("2 hours", "time"),
        ("3x", "multiple"),
        ("3 times", "multiple"),
        ("3 years", "years"),
        ("3-year", "years"),
        ("18 months", "time"),
        ("a team of 3", "people"),
        ("5 engineers", "people"),
        ("5 人", "people"),
        ("1000 events", "count"),
        ("1000", "count"),
    ],
)
def test_the_unit_of_a_written_number(text, unit):
    (quantity,) = quantities(text, [])

    assert quantity.measure.unit == unit


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("twelve engineers", [("twelve", [12.0], Measure("people"))]),
        ("three years", [("three", [3.0], Measure("years"))]),
        ("twenty percent", [("twenty", [20.0], Measure("percent"))]),
        ("twenty-five days", [("twenty-five", [25.0], Measure("time", 86_400.0))]),
        ("a team of five", [("five", [5.0], Measure("people"))]),
        ("tripled it", [("tripled", [3.0], Measure("multiple"))]),
        ("it halved", [("halved", [0.5], Measure("multiple"))]),
        ("one of the best", []),
        ("one service", []),
    ],
)
def test_number_words(text, expected):
    assert word_quantities(text) == expected


@pytest.mark.parametrize(
    ("text", "written", "values", "unit"),
    [
        ("十分之三", "十分之三", [30.0, 0.3], Measure("percent")),
        ("約三成", "三", [3.0, 30.0], Measure("percent")),
        ("百分之三十", "百分之三十", [30.0], Measure("percent")),
        ("三倍", "三", [3.0], Measure("multiple")),
        ("五人", "五", [5.0], Measure("people")),
        ("三年", "三", [3.0], Measure("years")),
        ("二十秒", "二十", [20.0], Measure("time", 1.0)),
    ],
)
def test_chinese_quantities_carry_their_kind(text, written, values, unit):
    assert (written, values, unit) in cjk_quantities(text)


def test_chinese_fractions_and_tenths_are_grounded_by_percent():
    assert check("成本降低十分之三。", "成本降低 30%。") == []
    assert check("成本降低約三成。", "成本降低 30%。") == []
    assert check("成本降低百分之三十。", "成本降低三成。") == []
    assert check("成本降低十分之四。", "成本降低 30%。")


def test_chinese_kinds_must_match_too():
    assert check("帶領三人團隊。", "帶領 3 人團隊。") == []
    assert check("累積三年經驗。", "帶領 3 人團隊。")
    assert check("效能提高三倍。", "效能提高 3x。") == []


@pytest.mark.parametrize(
    ("key", "hint"),
    [
        ("latency_cut_pct", "percent"),
        ("conversion_rate", "percent"),
        ("throughput_x", "multiple"),
        ("speedup", "multiple"),
        ("p95_latency", "time"),
        ("duration_s", "time"),
        ("tenure_years", "years"),
        ("team_size", "people"),
        ("engineers", "people"),
        ("orders", None),
        ("events_per_second", None),
    ],
)
def test_metric_name_hints(key, hint):
    assert key_hint(key) == hint


# --- time: years are their own kind, the rest is compared in seconds ----------


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Ran it for 30 years.", "Ran it for 30 months."),
        ("Ran it for 30 months.", "Ran it for 30 years."),
        ("負責 30 年。", "負責 30 個月。"),
        ("負責 30 個月。", "負責 30 年。"),
        ("Ran it for 3 years.", "Ran it for 3 weeks."),
        ("Cut it to 30 s.", "Cut it to 30 ms."),
        ("Cut it to 30 ms.", "Cut it to 30 seconds."),
        ("Cut it to 30 minutes.", "Cut it to 30 ms."),
        ("Done in 2 weeks.", "Done in 2 days."),
        ("Done in 2 days.", "Done in 2 weeks."),
        ("Done in 3 months.", "Done in 3 days."),
        ("Done in 10 hours.", "Done in 20 hours."),
        ("Done in 20 hours.", "Done in 10 hours."),
    ],
)
def test_different_durations_do_not_ground_each_other(bullet, text):
    assert check(bullet, text), (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Done in 24 hours.", "Done in 1 day."),
        ("Done in 1 day.", "Done in 24 hours."),
        ("Done in 90 minutes.", "Done in 1.5 hours."),
        ("Done in 2 weeks.", "Done in 14 days."),
        ("Done in 1 minute.", "Done in 60 seconds."),
        ("Done in 3 years.", "Done in three years."),
        ("負責 3 年。", "Ran it for 3 years."),
        ("Done in 2 months.", "Done in 2 months."),
        ("Done in 1.2 s.", "Done in 1200 ms."),
    ],
)
def test_the_same_duration_in_other_units_is_grounded(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Cut it to 140 ms.", "Cut it to 100 ms."),
        ("Cut it to 100 ms.", "Cut it to 140 ms."),
        ("Done in 14 days.", "Done in 10 days."),
        ("Done in 10 days.", "Done in 14 days."),
        ("Cut it to 40 ms.", "Cut it to 60 ms."),
        ("Cut it to 60 ms.", "Cut it to 40 ms."),
        ("Done in 10 hours.", "Done in 12 hours."),
        ("Done in 10 hours.", "Done in 15 hours."),
        ("Done in 2 minutes.", "Done in 3 minutes."),
        ("Done in 1 hour.", "Done in 80 minutes."),
        ("Done in 1 hour.", "Done in 89 minutes."),
        ("Done in 80 minutes.", "Done in 1 hour."),
        ("Done in 2 weeks.", "Done in 20 days."),
        ("Done in 2 weeks.", "Done in 21 days."),
        ("Done in 1 day.", "Done in 30 hours."),
    ],
)
def test_the_same_unit_needs_the_same_number_and_another_unit_a_near_exact_one(bullet, text):
    assert check(bullet, text), (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Done in 1 hour.", "Done in 59 minutes."),  # 1.7% apart: rounding, not a different claim
        ("Done in 7 days.", "Done in 1 week."),
        ("Done in 1.2 s.", "Done in 1200 ms."),
        ("Done in 3 years.", "Done in 3 years."),
    ],
)
def test_conversion_across_units_allows_two_percent(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


def test_the_two_percent_edge():
    assert check("Done in 1 hour.", "Done in 61 minutes.") == []  # 1.67%
    assert check("Done in 1 hour.", "Done in 62 minutes.")  # 3.3%


# --- twelve months are a year, nothing else crosses ----------


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Ran it for 2 years.", "Ran it for 24 months."),
        ("Ran it for 24 months.", "Ran it for 2 years."),
        ("Ran it for 1.5 years.", "Ran it for 18 months."),
        ("Ran it for 18 months.", "Ran it for 1.5 years."),
        ("負責 2 年。", "Ran it for 24 months."),
        ("Ran it for 24 個月。".replace("24 個月。", "24 months."), "負責 2 年。"),
    ],
)
def test_twelve_months_are_exactly_one_year(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Ran it for 30 years.", "Ran it for 30 months."),
        ("Ran it for 2 years.", "Ran it for 25 months."),
        ("Ran it for 2 years.", "Ran it for 104 weeks."),
        ("Ran it for 2 years.", "Ran it for 730 days."),
        ("Ran it for 25 months.", "Ran it for 2 years."),
    ],
)
def test_nothing_else_crosses_between_years_and_other_durations(bullet, text):
    assert check(bullet, text), (bullet, text)


# --- rates keep their denominator ----------


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Handled 1,000 events per minute.", "Handled 1,000 events per second."),
        ("Handled 1,000 events per second.", "Handled 1,000 events per minute."),
        ("Handled 1,000 events a day.", "Handled 1,000 events per hour."),
        ("Handled 1,000 events per second.", "Handled 1,000 events."),
        ("每分鐘處理 1,000 筆。", "每秒處理 1,000 筆。"),
        ("Handled 1,000 events/min.", "Handled 1,000 events/s."),
        ("Handled 301,000 events per minute.", "Handled 5,000 events per second."),
        ("Handled 5,000 events per minute.", "Handled 5,000 events per second."),
    ],
)
def test_a_rate_with_another_denominator_is_not_grounded(bullet, text):
    assert check(bullet, text), (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Handled 1,000 events per second.", "Handled 1,000 events per second."),
        ("Handled 1,000 events/s.", "Handled 1,000 events per second."),
        ("Handled 1,000 events a second.", "Handled 1,000 events per sec."),
        ("Handled 1,000 events per hour.", "Handled 1,000 events every hour."),
        ("Handled 1,000 events.", "Handled 1,000 events per second."),  # says less: not blamed
        ("每秒處理 1,000 筆。", "Handled 1,000 events per second."),
        ("Handled 300,000 events per minute.", "Handled 5,000 events per second."),
        ("Handled 5,000 events/s.", "Handled 300,000 events per minute."),
        ("Handled 120 events per hour.", "Handled 2 events per minute."),
    ],
)
def test_the_same_rate_is_grounded(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


def test_a_metric_named_for_a_time_unit_grounds_the_same_duration_in_any_unit():
    metrics = {"latency_ms": 30}

    assert check("Cut it to 30 ms.", "Cut latency.", metrics) == []
    assert check("Cut it to 0.03 seconds.", "Cut latency.", metrics) == []
    assert check("Cut it to 30 seconds.", "Cut latency.", metrics)
    assert check("Cut it to 30 minutes.", "Cut latency.", metrics)


# --- magnitudes always scale, in both directions ----------


@pytest.mark.parametrize(
    "bullet",
    [
        "Served 10M customers.",
        "Served 10 million customers.",
        "Served 10 billion customers.",
        "Served 10 M customers.",
        "Served 10B customers.",
        "Served 10 thousand customers.",
        "Served 10k customers.",
        "Served 10K customers.",
        "服務 10 萬名客戶。",
        "服務 10 億名客戶。",
        "服務十萬名客戶。",
    ],
)
def test_a_magnitude_does_not_fall_back_to_the_unscaled_number(bullet):
    assert blocked(bullet, "Served 10 customers.", {"customers": 10})


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Served 10 customers.", "Served 10M customers."),
        ("Served 10 customers.", "Served 10 million customers."),
        ("Served 10 customers.", "Served 10k customers."),
        ("Served 10 customers.", "服務 10 萬名客戶。"),
        ("Served 10 customers.", "Served 10 billion customers."),
    ],
)
def test_the_unscaled_number_does_not_ground_a_scaled_source(bullet, text):
    assert check(bullet, text), (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Served 10M customers.", "Served 10 million customers."),
        ("Served 10 million customers.", "Served 10M customers."),
        ("Served 10 million customers.", "Served 10,000,000 customers."),
        ("Served 10,000,000 customers.", "Served 10M customers."),
        ("Served 10k customers.", "Served 10 thousand customers."),
        ("Served 10 thousand customers.", "Served 10,000 customers."),
        ("Served 1.5 million customers.", "Served 1,500,000 customers."),
        ("Served 2B customers.", "Served 2 billion customers."),
        ("服務 3 萬名客戶。", "Served 30,000 customers."),
        ("服務三萬名客戶。", "Served 30k customers."),
        ("服務三億名客戶。", "Served 300 million customers."),
        ("Served 30,000 customers.", "服務 3 萬名客戶。"),
    ],
)
def test_the_scaled_values_are_compared(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


def test_a_lower_case_m_after_a_space_is_not_a_million():
    from jobagent.core.validators.numbers_grounded import quantities

    (quantity,) = quantities("a 10 m cable", [])

    assert quantity.candidates == [10.0]


def test_a_chinese_magnitude_is_compared_in_both_directions():
    assert check("服務 3 人。", "服務 3 萬人。")
    assert check("服務 3 萬人。", "服務 3 人。")
    assert check("服務 3 億人。", "服務 3 萬人。")


# --- money ----------


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Saved $30k a year.", "Served 30k users."),
        ("Served 30k users.", "Saved $30k a year."),
        ("Saved NT$30,000.", "Served 30,000 users."),
        ("Saved USD 30,000.", "Served 30,000 users."),
        ("Saved 30,000 元。", "Served 30,000 users."),
        ("Saved 30 percent.", "Saved $30."),
        ("Saved $30.", "Saved 30 percent."),
        ("節省三萬元。", "服務三萬名客戶。"),
        ("服務三萬名客戶。", "節省三萬元。"),
    ],
)
def test_money_is_its_own_kind(bullet, text):
    assert check(bullet, text), (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Saved $30k.", "Saved $30,000."),
        ("Saved NT$30,000.", "Saved 30,000 TWD."),
        ("Saved USD 30,000.", "Saved US$30k."),
        ("Saved 30,000 dollars.", "Saved $30k."),
        ("節省三萬元。", "Saved NT$30,000."),
        ("節省 30,000 元。", "節省新台幣三萬元。"),
        ("Saved SGD 5,000 a month.", "Saved S$5,000 per month."),
        ("Saved $5,000 a month.", "Saved $5,000 per month."),
    ],
)
def test_the_same_amount_in_the_same_currency_kind_is_grounded(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Saved NT$30,000.", "Saved US$30,000."),
        ("Saved US$30,000.", "Saved NT$30,000."),
        ("Saved USD 30,000.", "Saved TWD 30,000."),
        ("Saved SGD 30,000.", "Saved USD 30,000."),
        ("Saved S$30,000.", "Saved NT$30,000."),
        ("Saved $30,000.", "Saved NT$30,000."),
        ("Saved NT$30,000.", "Saved $30,000."),
        ("Saved $30,000.", "Saved S$30,000."),
        ("Saved 30,000 元。".replace("。", "."), "Saved US$30,000."),
        ("節省三萬元。", "Saved 美金三萬."),
        ("Saved 30,000 美金.", "Saved NT$30,000."),
        ("Saved EUR 30,000.", "Saved GBP 30,000."),
        ("Saved RMB 30,000.", "Saved NT$30,000."),
    ],
)
def test_different_currencies_do_not_ground_each_other(bullet, text):
    assert check(bullet, text), (bullet, text)


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Saved $30,000.", "Saved US$30,000."),
        ("Saved US$30,000.", "Saved $30,000."),
        ("Saved $30,000.", "Saved USD 30,000."),
        ("Saved USD 30,000.", "Saved 30,000 美金."),
        ("Saved NT$30,000.", "Saved 30,000 元."),
        ("Saved NT$30,000.", "Saved 台幣 30,000."),
        ("節省 30,000 元。", "Saved TWD 30,000."),
        ("Saved SGD 30,000.", "Saved S$30,000."),
        ("Saved 30,000 dollars.", "Saved $30,000."),
        ("Saved ¥30,000.", "Saved ¥30,000."),
    ],
)
def test_the_same_currency_group_grounds_the_amount(bullet, text):
    assert check(bullet, text) == [], (bullet, text)


def test_a_money_rate_keeps_its_denominator():
    assert check("Saved $5,000 a year.", "Saved $5,000 per month.")


# --- tech: Postgres ----------


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Tuned Postgres.", "Tuned PostgreSQL."),
        ("Tuned PostgreSQL.", "Tuned Postgres."),
        ("Tuned psql queries.", "Tuned PostgreSQL."),
        ("Tuned PostgreSQL.", "Tuned postgres for search."),
    ],
)
def test_postgres_and_postgresql_are_the_same_technology(bullet, text):
    from jobagent.core.validators.tech_grounded import tech_grounded

    item = source(text=text, tags=("python",))
    draft = ResumeDraft(bullets=(Bullet(text=bullet, source_item_ids=("src-item",)),))

    assert tech_grounded(draft, {"src-item": item}, Context()) == []


def test_a_metric_named_in_minutes_grounds_a_number_the_text_gives_without_a_unit():
    from jobagent.core.experience import ExperienceItem
    from jobagent.core.validators import Bullet, Context, ResumeDraft
    from jobagent.core.validators.numbers_grounded import numbers_grounded

    item = ExperienceItem(
        id="obs-mttd",
        kind="achievement",
        org="P",
        period_start="2024-08",
        text="Cut mean time to detect incidents from 30 to 5 minutes.",
        metrics={"mttd_minutes": [30, 5]},
        tags=["grafana"],
    )

    def findings(text):
        draft = ResumeDraft(bullets=(Bullet(text=text, source_item_ids=("obs-mttd",)),))
        return numbers_grounded(draft, {item.id: item}, Context())

    assert findings("事故平均偵測時間從 30 分鐘降到 5 分鐘") == []
    assert findings("Cut detection time from 30 minutes to 5 minutes") == []
    # the metric says minutes, not hours or seconds, and not a number it does not have
    assert findings("事故平均偵測時間從 30 小時降到 5 小時")
    assert findings("事故平均偵測時間從 40 分鐘降到 5 分鐘")


def test_the_unit_of_a_metric_is_borrowed_only_for_a_shared_unit_range():
    from jobagent.core.experience import ExperienceItem
    from jobagent.core.validators import Bullet, Context, ResumeDraft
    from jobagent.core.validators.numbers_grounded import numbers_grounded

    def blocked(text_in_item, metrics, bullet):
        item = ExperienceItem(
            id="x-item", kind="achievement", org="P", period_start="2024-08",
            text=text_in_item, metrics=metrics, tags=["grafana"],
        )  # fmt: skip
        draft = ResumeDraft(bullets=(Bullet(text=bullet, source_item_ids=("x-item",)),))
        return bool(numbers_grounded(draft, {item.id: item}, Context()))

    # a metric whose name says nothing about the unit must not vouch for a unit
    unitless = {"latency_p99": 30, "cost_usd": 12}
    text = "Reduced errors by 30% across 12 services."
    for bullet in ("30 minutes", "30 hours", "30 seconds", "30 ms", "$12", "12 dollars"):
        assert blocked(text, unitless, f"Cut errors across {bullet}"), bullet
    # a single minutes metric with no sibling written in minutes is not a shared-unit range
    assert blocked("Served 30 users.", {"users_minutes": 30}, "Served for 30 minutes")
    # a list in minutes where only one value carries the unit in the text: the other borrows it
    shared = "Cut detection from 30 to 5 minutes."
    assert not blocked(shared, {"mttd_minutes": [30, 5]}, "從 30 分鐘降到 5 分鐘")
    for wrong in ("30 hours", "30 seconds", "30 days", "300 minutes", "3.0 minutes"):
        assert blocked(shared, {"mttd_minutes": [30, 5]}, f"Cut detection to {wrong}"), wrong
