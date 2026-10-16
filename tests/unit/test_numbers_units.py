"""numbers_grounded compares what a number measures, not only its value (Task 37b)."""

import pytest

from jobagent.core.experience import ExperienceItem
from jobagent.core.validators import Bullet, Context, ResumeDraft
from jobagent.core.validators.numbers import cjk_quantities
from jobagent.core.validators.numbers_grounded import numbers_grounded
from jobagent.core.validators.units import classify, key_hint, word_quantities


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


def test_time_is_one_kind_whatever_the_unit_the_known_limit():
    # "2 days" grounds "two weeks": units are compared by kind, not converted
    assert check("Cut it by half in two weeks.", "Cut it by half in 2 days.") == []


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
        ("18 months", "years"),
        ("a team of 3", "people"),
        ("5 engineers", "people"),
        ("5 人", "people"),
        ("1000 events", "count"),
        ("1000", "count"),
    ],
)
def test_the_unit_of_a_written_number(text, unit):
    from jobagent.core.experience import scan_numbers

    (quantity,) = scan_numbers(text)

    assert classify(text, quantity) == unit


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("twelve engineers", [("twelve", [12.0], "people")]),
        ("three years", [("three", [3.0], "years")]),
        ("twenty percent", [("twenty", [20.0], "percent")]),
        ("twenty-five days", [("twenty-five", [25.0], "time")]),
        ("a team of five", [("five", [5.0], "people")]),
        ("tripled it", [("tripled", [3.0], "multiple")]),
        ("it halved", [("halved", [0.5], "multiple")]),
        ("one of the best", []),
        ("one service", []),
    ],
)
def test_number_words(text, expected):
    assert word_quantities(text) == expected


@pytest.mark.parametrize(
    ("text", "written", "values", "unit"),
    [
        ("十分之三", "十分之三", [30.0, 0.3], "percent"),
        ("約三成", "三", [3.0, 30.0], "percent"),
        ("百分之三十", "百分之三十", [30.0], "percent"),
        ("三倍", "三", [3.0], "multiple"),
        ("五人", "五", [5.0], "people"),
        ("三年", "三", [3.0], "years"),
        ("二十秒", "二十", [20.0], "time"),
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
