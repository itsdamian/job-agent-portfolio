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
