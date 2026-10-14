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
    ("JPY", re.compile(r"\bjpy\b|¥|日圓|日元")),
    ("EUR", re.compile(r"\beur\b|€")),
    ("GBP", re.compile(r"\bgbp\b|£")),
)
_PERIODS = (
    ("hour", re.compile(r"/\s*h(?:ou)?r\b|per\s+hour|hourly|時薪|每小時|/\s*小時")),
    ("month", re.compile(r"/\s*mo(?:nth)?\b|per\s+month|monthly|月薪|每月|/\s*月|\bpm\b")),
    ("year", re.compile(r"/\s*y(?:ea)?r\b|per\s+year|annual|yearly|年薪|每年|/\s*年|\bpa\b")),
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


def parse_salary(text: str | None) -> SalaryRange | None:
    """Currency, period and range from text such as "NT$60,000 - 80,000 per month",
    "月薪 6萬至8萬 新台幣", "$100k/yr" (a bare "$" has no currency, so None)."""
    if not text:
        return None
    folded = unicodedata.normalize("NFKC", text).casefold()
    currency = next((code for code, pattern in _CURRENCIES if pattern.search(folded)), None)
    period = next((name for name, pattern in _PERIODS if pattern.search(folded)), None)
    if currency is None or period is None:
        return None
    amounts: list[Decimal] = []
    for match in _AMOUNT.finditer(folded):
        value = Decimal(match.group(1).replace(",", ""))
        unit = match.group(2)
        if unit:
            value *= _SCALE[unit.lower()]
        if 0 < value < MAX_PLAUSIBLE:
            amounts.append(value)
    # Digits that belong to other words ("5 years", "2 days") must not read as pay.
    amounts = [a for a in amounts if _plausible(a, period, currency)]
    if not amounts:
        return None
    return SalaryRange(min(amounts), max(amounts), currency, period)


def _plausible(amount: Decimal, period: str, currency: str) -> bool:
    """A cheap sanity floor so stray small numbers are not taken for pay."""
    floors = {"hour": Decimal(1), "month": Decimal(1000), "year": Decimal(10000)}
    if currency in ("USD", "EUR", "GBP"):
        floors = {"hour": Decimal(1), "month": Decimal(100), "year": Decimal(1000)}
    return amount >= floors[period]
