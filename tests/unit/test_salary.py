from decimal import Decimal

import pytest

from jobagent.core.salary import SalaryRange, parse_salary


@pytest.mark.parametrize(
    ("text", "low", "high", "currency", "period"),
    [
        ("NT$60,000 - 80,000 per month", 60000, 80000, "TWD", "month"),
        ("NT$ 60,000/mo", 60000, 60000, "TWD", "month"),
        ("TWD 70000 monthly", 70000, 70000, "TWD", "month"),
        ("月薪 新台幣 50,000 至 70,000", 50000, 70000, "TWD", "month"),
        ("月薪6萬至8萬 台幣", 60000, 80000, "TWD", "month"),
        ("年薪 新台幣 100萬", 1000000, 1000000, "TWD", "year"),
        ("NT$1,200,000 per year", 1200000, 1200000, "TWD", "year"),
        ("USD 100k - 140k per year", 100000, 140000, "USD", "year"),
        ("US$50/hr", 50, 50, "USD", "hour"),
        ("ＮＴ＄６０，０００　月薪", 60000, 60000, "TWD", "month"),
        ("£45,000 per year", 45000, 45000, "GBP", "year"),
    ],
)
def test_readable_salaries(text, low, high, currency, period):
    assert parse_salary(text) == SalaryRange(Decimal(low), Decimal(high), currency, period)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "Competitive",
        "Negotiable",
        "面議",
        "$100k/yr",  # a bare dollar sign names no currency
        "NT$60,000",  # no period
        "per month",  # no amount or currency
        "NT$ 5 per month",  # too small to be pay
        "月薪 面議 新台幣",
    ],
)
def test_unreadable_salaries_are_unknown(text):
    assert parse_salary(text) is None


def test_stray_numbers_are_not_pay():
    parsed = parse_salary("NT$60,000 per month, 5 years experience, 2 days remote")

    assert (parsed.low, parsed.high) == (Decimal(60000), Decimal(60000))


def test_monthly_conversion():
    assert SalaryRange(Decimal(120000), Decimal(240000), "TWD", "year").monthly() == (
        Decimal(10000),
        Decimal(20000),
    )
    assert SalaryRange(Decimal(60000), Decimal(80000), "TWD", "month").monthly() == (
        Decimal(60000),
        Decimal(80000),
    )
    assert SalaryRange(Decimal(50), Decimal(60), "USD", "hour").monthly() is None


# --- QA round: readings that were wrong ----------


@pytest.mark.parametrize(
    "text",
    [
        "月薪 6萬 年薪 72萬 新台幣",  # two periods
        "NT$60,000 per month, NT$720,000 per year",
        "NT$5,000/hr or NT$60,000 per month",
        "NT$60,000 per month (about US$2,000 per month)",  # two currencies
        "NT$60,000 or USD 2,000 per month",
        "¥300,000 per month",  # yen or yuan: no code, no currency
        "￥300,000 月薪",
        "¥ 25,000 per month 人民幣 and 日圓",  # two explicit currencies
        "月薪 30萬 日圓 人民幣",
    ],
)
def test_ambiguous_texts_are_unknown(text):
    assert parse_salary(text) is None


def test_a_yen_amount_with_a_code_is_still_read():
    parsed = parse_salary("JPY 400,000 per month ¥")
    assert parsed is not None and parsed.currency == "JPY"
    assert parse_salary("人民幣 25,000 月薪").currency == "CNY"


@pytest.mark.parametrize(
    ("text", "high"),
    [
        ("NT$60,000 per month + 401k", 60000),
        ("NT$60,000 per month, 401k match", 60000),
        ("NT$60,000 per month + 403b", 60000),
        ("NT$60,000 per month + 15 days leave", 60000),
        ("NT$60,000 per month, 12 months guaranteed", 60000),
        ("NT$60,000 per month + 10% bonus", 60000),
        ("NT$60,000 per month, 5 years experience, 2 days remote, 3 weeks leave", 60000),
        ("NT$60,000 per month for 8 hours", 60000),
        ("月薪 NT$60,000 另有 20 天年假", 60000),
        ("NT$60,000 per month, 1000 employees", 60000),
    ],
)
def test_numbers_that_are_not_pay_are_ignored(text, high):
    parsed = parse_salary(text)

    assert parsed is not None
    assert (parsed.low, parsed.high) == (Decimal(high), Decimal(high))


@pytest.mark.parametrize("text", ["NT$60,000 6pm start", "NT$60,000 start at 6 pm", "NT$60,000 pa"])
def test_clock_times_and_abbreviations_are_not_periods(text):
    assert parse_salary(text) is None


def test_yearly_wording_in_another_clause_does_not_change_the_pay_period():
    parsed = parse_salary("NT$60,000 per month, annual review")

    assert parsed is not None and parsed.period == "month"


def test_an_annual_figure_written_with_the_year_sign_after_it_still_reads():
    parsed = parse_salary("NT$1,200,000/年")

    assert parsed is not None and parsed.period == "year" and parsed.high == Decimal(1200000)


# --- QA round 3: readings that regressed ----------


@pytest.mark.parametrize(
    ("text", "low", "high", "period"),
    [
        ("年薪 NT$ 1,000,000 年終另計", 1000000, 1000000, "year"),
        ("年薪 100萬 年終 2 個月 新台幣", 1000000, 1000000, "year"),
        ("月薪 NT$ 60,000，每年調薪", 60000, 60000, "month"),
        ("NT$ 50,000 monthly, review yearly", 50000, 50000, "month"),
        ("US$60-80k per year", 60000, 80000, "year"),
        ("月薪 NT$ 5-8萬", 50000, 80000, "month"),
        ("NT$60,000 - 80,000 per month", 60000, 80000, "month"),
        ("NT$ 60,000 per month; salary reviewed annually", 60000, 60000, "month"),
        ("月薪 6萬至8萬 新台幣", 60000, 80000, "month"),
    ],
)
def test_regressed_readings_are_read_again(text, low, high, period):
    parsed = parse_salary(text)

    assert parsed is not None
    assert (parsed.low, parsed.high, parsed.period) == (Decimal(low), Decimal(high), period)


@pytest.mark.parametrize(
    "text",
    [
        "月薪 6萬，年薪 72萬 新台幣",  # two pay clauses with two periods
        "NT$50,000 monthly, NT$600,000 yearly",
        "月薪 NT$ 60,000 年薪 NT$ 720,000",
    ],
)
def test_two_pay_clauses_with_different_periods_stay_unknown(text):
    assert parse_salary(text) is None


def test_a_pay_with_the_period_in_an_odd_place_still_reads():
    parsed = parse_salary("NT$60,000，月薪")  # the period has no figure in its clause

    assert parsed is not None and parsed.period == "month"


def test_a_year_sign_after_a_real_count_is_still_not_pay():
    # "5 年" is a duration, but "年薪" and "年終" are not
    parsed = parse_salary("月薪 NT$60,000，5 年經驗")

    assert parsed is not None and parsed.high == Decimal(60000)
