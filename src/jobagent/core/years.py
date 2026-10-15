"""Years of experience and the career window, computed from dates (spec 4.3, plan D7).

The LLM never does this arithmetic. Two numbers come out of the experience database:

- full years: the months covered by any of the chosen periods, overlaps counted once;
- recent years: the part of those months on or after ``RECENT_SINCE`` (the user's rule: when
  recent experience is enough, the resume lists only 2024 to now).

``choose_window`` then picks ``recent_only`` when the recent months reach the posting's
requirement, else ``full_history``.

Periods are whole calendar months, both ends inclusive: 2020-01 to 2020-12 is 12 months, and
an ongoing period (no end) runs through the month of ``as_of``. ``as_of`` is always passed in
explicitly, so nothing here reads the clock and every result is reproducible in tests.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Literal

from jobagent.core.experience import ExperienceItem

# "近期年資足夠時只列 2024 年至今的經歷" (spec section 5, user rule).
RECENT_SINCE = date(2024, 1, 1)

CareerWindow = Literal["recent_only", "full_history"]

# Kinds that are stretches of work; skills, education and certifications are not tenure.
WORK_KINDS: frozenset[str] = frozenset({"role"})


@dataclass(frozen=True, slots=True)
class Period:
    """A stretch of time in whole months. ``end`` None means it is still going on."""

    start: date
    end: date | None = None

    def __post_init__(self) -> None:
        if self.end is not None and _month_index(self.end) < _month_index(self.start):
            raise ValueError("period ends before it starts")


@dataclass(frozen=True, slots=True)
class Tenure:
    total_months: int
    recent_months: int

    @property
    def total_years(self) -> Decimal:
        return months_to_years(self.total_months)

    @property
    def recent_years(self) -> Decimal:
        return months_to_years(self.recent_months)


def _month_index(day: date) -> int:
    return day.year * 12 + day.month - 1


def months_to_years(months: int) -> Decimal:
    """Months as years with one decimal, halves rounded up (35 months -> 2.9, 3 months -> 0.3).
    This is what is stored and shown; decisions use the exact month counts."""
    return (Decimal(months) / 12).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def covered_months(periods: Iterable[Period], *, as_of: date) -> set[int]:
    """Month indexes (year * 12 + month - 1) covered by at least one period up to ``as_of``.
    Periods starting after ``as_of`` add nothing; later ends are cut at ``as_of``."""
    last = _month_index(as_of)
    covered: set[int] = set()
    for period in periods:
        first = _month_index(period.start)
        end = last if period.end is None else min(_month_index(period.end), last)
        covered.update(range(first, end + 1))
    return covered


def compute_tenure(
    periods: Iterable[Period], *, as_of: date, recent_since: date = RECENT_SINCE
) -> Tenure:
    """Total and recent months of experience; overlapping periods are counted once."""
    months = covered_months(periods, as_of=as_of)
    since = _month_index(recent_since)
    return Tenure(len(months), sum(1 for m in months if m >= since))


def periods_from_items(
    items: Iterable[ExperienceItem],
    *,
    kinds: Collection[str] = WORK_KINDS,
    tags: Collection[str] | None = None,
) -> list[Period]:
    """Periods of the items of the given kinds, optionally only those sharing a tag (case
    insensitive, any of ``tags``), e.g. the years of Python. Items without a start, and roles
    that do not count toward tenure, are skipped."""
    wanted = None if tags is None else {t.casefold() for t in tags}
    periods = []
    for item in items:
        if item.kind not in kinds or item.period_start is None:
            continue
        if not item.counts_toward_tenure:
            continue
        if wanted is not None and not wanted & {t.casefold() for t in item.tags}:
            continue
        periods.append(Period(item.period_start, item.period_end))
    return periods


def choose_window(recent_months: int, required_years: float | int | str | None) -> CareerWindow:
    """``recent_only`` when the recent months reach the required years, else ``full_history``.

    Compared exactly in months (3 years needs 36 months, 35 does not). With no requirement
    (None or 0) recent experience is enough as long as there is any; with none at all the
    resume has to show the full history.
    """
    if recent_months < 0:
        raise ValueError("recent_months must not be negative")
    required = Fraction(0) if required_years is None else Fraction(str(required_years))
    if required < 0:
        raise ValueError("required_years must not be negative")
    if recent_months > 0 and recent_months >= required * 12:
        return "recent_only"
    return "full_history"
