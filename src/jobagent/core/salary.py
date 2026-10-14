"""Reading the salary text of a job alert (spec 4.1: salary_text is free text).

Only what can be read with confidence is read. Anything else returns None and the caller
treats the salary as unknown, never as a mismatch: a hard salary filter must not drop a job
because its pay was written in a way we do not understand.
"""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

_CURRENCIES = (
    ("TWD", re.compile(r"nt\s*\$|\bntd\b|\btwd\b|新台幣|新臺幣|台幣|臺幣|nt元")),
    ("USD", re.compile(r"us\s*\$|\busd\b|美金|美元")),
    ("JPY", re.compile(r"\bjpy\b|日圓|日元|日幣")),
    ("CNY", re.compile(r"\bcny\b|\brmb\b|人民幣")),
    ("EUR", re.compile(r"\beur\b|€")),
    ("GBP", re.compile(r"\bgbp\b|£")),
)
_PERIODS = (
    ("hour", re.compile(r"/\s*h(?:ou)?r\b|per\s+hour|hourly|時薪|每小時|/\s*小時")),
    ("month", re.compile(r"/\s*mo(?:nth)?\b|per\s+month|monthly|月薪|每月|/\s*月")),
    ("year", re.compile(r"/\s*y(?:ea)?r\b|per\s+year|annual|yearly|年薪|每年|/\s*年")),
)
_AMOUNT = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|萬|万|千)?", re.IGNORECASE)
_SCALE = {"k": Decimal(1000), "千": Decimal(1000), "萬": Decimal(10000), "万": Decimal(10000)}
MAX_PLAUSIBLE = Decimal(10_000_000_000)


@dataclass(frozen=True, slots=True)
class SalaryRange:
    low: Decimal
    high: Decimal  # equals low when only a floor or a single figure is given
    currency: str  # ISO 4217
    period: str  # hour | month | year

    def monthly(self) -> tuple[Decimal, Decimal] | None:
        """(low, high) per month, or None for hourly pay (hours per month are not known)."""
        if self.period == "month":
            return self.low, self.high
        if self.period == "year":
            return self.low / 12, self.high / 12
        return None


# A yen sign could be Japanese yen or Chinese yuan: without a code or a word it names nothing.
_AMBIGUOUS_SYMBOL = re.compile(r"[¥$]")
# Numbers that are not pay: retirement plans, and amounts followed by a unit of something else.
_NOT_PAY = re.compile(r"\b40[13][kb]\b")
_UNIT_AFTER = re.compile(
    r"\s*(?:%|days?\b|weeks?\b|years?\b|yrs?\b|months\b|hours?\b|hrs?\b|天|日|週|周|個月|"
    r"年(?![薪終终資资])|小時|人|employees?\b|people\b|staff\b)"
)


def parse_salary(text: str | None) -> SalaryRange | None:
    """Currency, period and range from text such as "NT$60,000 - 80,000 per month",
    "月薪 6萬至8萬 新台幣", "USD 100k/yr".

    Unknown rather than wrong: None when the currency or the period is missing or when the
    text names more than one of either ("月薪 6萬 年薪 72萬", "NT$60,000 or US$2,000"), and a
    bare "$" or "¥" names no currency."""
    if not text:
        return None
    folded = _NOT_PAY.sub(" ", unicodedata.normalize("NFKC", text).casefold())
    currencies = {code for code, pattern in _CURRENCIES if pattern.search(folded)}
    if len(currencies) != 1:
        return None
    found = _amounts(folded)
    periods = _periods(folded, found)
    if len(periods) != 1:
        return None
    (currency,) = currencies
    (period,) = periods
    amounts = [v for _, v in found if 0 < v < MAX_PLAUSIBLE and _plausible(v, period, currency)]
    if not amounts:
        return None
    return SalaryRange(min(amounts), max(amounts), currency, period)


# Clause breaks: punctuation, but not the comma inside "60,000".
_CLAUSE_BREAK = re.compile(r"(?<!\d),|,(?!\d)|[，。;；、\n|]")
_RANGE_SEPARATOR = re.compile(r"\s*(?:-|–|—|~|〜|至|到|to)\s*$")


def _amounts(folded: str) -> list[tuple[int, Decimal]]:
    """(position, value) of every figure that can be pay. "60-80k" is 60k to 80k."""
    matches = [
        m
        for m in _AMOUNT.finditer(folded)
        if not folded[: m.start()].rstrip().endswith("+")  # "+ 15 days", "+ 401k"
        and not _UNIT_AFTER.match(folded, m.end())
    ]
    found: list[tuple[int, Decimal]] = []
    for i, match in enumerate(matches):
        unit = match.group(2)
        if unit is None and i + 1 < len(matches) and "," not in match.group(1):
            following = matches[i + 1]
            if following.group(2) and _RANGE_SEPARATOR.search(
                folded[match.end() : following.start()]
            ):
                unit = following.group(2)  # the unit written once, after the range
        value = Decimal(match.group(1).replace(",", ""))
        if unit:
            value *= _SCALE[unit.lower()]
        found.append((match.start(), value))
    return found


def _periods(folded: str, found: list[tuple[int, Decimal]]) -> set[str]:
    """The pay periods named in clauses that contain a figure: "每年調薪" or "review yearly"
    next to the pay say nothing about the pay itself. When no such clause names one, any
    period in the text counts (unusual punctuation)."""
    positions = [pos for pos, _ in found]
    in_pay_clauses: set[str] = set()
    start = 0
    for end in [m.start() for m in _CLAUSE_BREAK.finditer(folded)] + [len(folded)]:
        if any(start <= pos < end for pos in positions):
            clause = folded[start:end]
            in_pay_clauses |= {n for n, pattern in _PERIODS if pattern.search(clause)}
        start = end + 1
    if in_pay_clauses:
        return in_pay_clauses
    return {name for name, pattern in _PERIODS if pattern.search(folded)}


def _plausible(amount: Decimal, period: str, currency: str) -> bool:
    """A cheap sanity floor so stray small numbers are not taken for pay."""
    floors = {"hour": Decimal(1), "month": Decimal(1000), "year": Decimal(10000)}
    if currency in ("USD", "EUR", "GBP"):
        floors = {"hour": Decimal(1), "month": Decimal(100), "year": Decimal(1000)}
    return amount >= floors[period]
