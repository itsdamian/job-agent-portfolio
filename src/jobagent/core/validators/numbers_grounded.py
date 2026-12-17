"""numbers_grounded: every number in a bullet appears, for the same kind of thing, in the text or
metrics of a cited item.

Reuses the number reading of the experience lint (core/experience.py), so the rules that
admitted a number into the database are the rules that check it on the resume: ``1,000``,
``30%``, ``3x``, ``10k``, decimals, fractions, full-width digits; years are skipped only in
the four unmistakable year forms (``2000 users`` is a count); the years of a cited item's
period count as known numbers. Chinese numerals (三年, 兩百人, 百分之三十, 十分之三), English
number words (twelve engineers, three years, twenty percent, team of five) and multiples
(doubled, tripled, halved) are read too.

A number is compared with what it measures (see ``units``): percent, time (compared in seconds,
within a factor of 1.5), multiple, years, people, money or a plain count, and a rate keeps its
denominator. A magnitude always scales: "10M" and "10 million" are 10,000,000 and never 10, in
the bullet and in the source alike, so "10 customers" does not ground "10M" and "10M" does not
ground "10".
"""

import math
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from jobagent.core.experience import ExperienceItem, scan_numbers

from .numbers import cjk_quantities
from .types import Context, Finding, ResumeDraft, SourceItems, cited_items
from .units import (
    SCALE_GLUED,
    UNIT_TOLERANCE,
    Measure,
    classify,
    key_measure,
    magnitude_after,
    same_measure,
    word_quantities,
)

NAME = "numbers_grounded"


@dataclass(frozen=True, slots=True)
class Quantity:
    written: str
    candidates: list[float]
    measure: Measure

    @property
    def unit(self) -> str:
        return self.measure.unit


@dataclass(frozen=True, slots=True)
class Known:
    value: float
    measure: Measure | None  # None: a metric that says nothing about its kind (any kind)
    loose: bool = False  # from a metric: the time unit and the rate are not written down


def quantities(text: str, tags: list[str]) -> list[Quantity]:
    folded = unicodedata.normalize("NFKC", text)
    found = []
    for q in scan_numbers(folded, tags=tags):
        factor, end = magnitude_after(folded, q.end, q.unit)
        values, glued = q.candidates, q.unit
        if q.unit in SCALE_GLUED:
            values, glued = [q.candidates[-1]], ""  # 10k, 3萬: the scaled value only
        elif factor != 1.0:
            values, glued = [c * factor for c in q.candidates], ""  # 10 million, 10 M
        found.append(Quantity(q.written, values, classify(folded, q.start, end, glued)))
    found += [Quantity(w, v, m) for w, v, m in cjk_quantities(folded)]
    found += [Quantity(w, v, m) for w, v, m in word_quantities(folded)]
    return found


def _metric_entries(metrics: Mapping[str, Any]) -> list[tuple[str, list[float]]]:
    """Each numeric metric as (key, its values): a list metric such as [30, 5] is one entry."""
    entries: list[tuple[str, list[float]]] = []
    for key, value in metrics.items():
        numbers = [
            float(v)
            for v in (value if isinstance(value, list) else [value])
            if isinstance(v, int | float) and not isinstance(v, bool)
        ]
        if numbers:
            entries.append((key, numbers))
    return entries


def known_quantities(item: ExperienceItem) -> list[Known]:
    """What an item states: its text (with kinds), its metrics (kind from the same value in the
    text, else from the metric's name, else any) and the years of its period (any kind)."""
    from_text = quantities(item.text, item.tags)
    known = [Known(c, q.measure) for q in from_text for c in q.candidates]

    def written_as(value: float) -> list[Measure]:
        return [q.measure for q in from_text for c in q.candidates if math.isclose(c, value)]

    for key, values in _metric_entries(item.metrics):
        hint = key_measure(key)
        for value in values:
            written = written_as(value)
            measures = written or ([hint] if hint else [])
            if measures:
                known.extend(Known(value, m, loose=not written) for m in measures)
            else:
                known.append(Known(value, None))
            # "from 30 to 5 minutes" writes the unit once, after the 5. The metric mttd_minutes:
            # [30, 5] says the 30 is minutes too. That reading is allowed only for exactly this
            # shape: a time unit that names its seconds, on a number the text writes as a bare
            # count, when another value of the same metric is written with that very unit.
            # Anything looser would let a metric named latency_p99 vouch for "30 hours".
            if (
                written
                and hint is not None
                and hint.unit == "time"
                and hint.seconds
                and all(m.unit == "count" for m in written)
                and any(
                    hint in written_as(other) for other in values if not math.isclose(other, value)
                )
            ):
                known.append(Known(value, hint, loose=True))
    known.extend(
        Known(float(d.year), None) for d in (item.period_start, item.period_end) if d is not None
    )
    return known


def _same_value(bullet: Quantity, candidate: float, known: Known) -> bool:
    """The same amount: a time in the same unit must be the same number, in another unit it is
    converted first (2% apart at most); a rate is compared per second; 12 months are 1 year."""
    bm, km = bullet.measure, known.measure
    if km is None:
        return math.isclose(candidate, known.value, rel_tol=1e-9, abs_tol=1e-9)
    if {bm.unit, km.unit} == {"years", "time"}:
        return _years_and_months(bm, candidate, km, known.value)
    if bm.unit == "time" and bm.seconds and km.seconds and bm.seconds != km.seconds:
        a, b = candidate * bm.seconds, known.value * km.seconds
        return math.isclose(a, b, rel_tol=UNIT_TOLERANCE)
    if not known.loose and bm.per and km.per:
        return math.isclose(candidate / bm.per, known.value / km.per, rel_tol=1e-6)
    return math.isclose(candidate, known.value, rel_tol=1e-9, abs_tol=1e-9)


_MONTH = 2_592_000.0


def _years_and_months(bm: Measure, value: float, km: Measure, known_value: float) -> bool:
    """Exactly 12 months to the year: "18 months" is "1.5 years"; nothing else crosses."""
    if bm.unit == "years" and km.unit == "time" and km.seconds == _MONTH:
        return math.isclose(value * 12, known_value, rel_tol=1e-9)
    if bm.unit == "time" and bm.seconds == _MONTH and km.unit == "years":
        return math.isclose(value, known_value * 12, rel_tol=1e-9)
    return False


def _grounded(quantity: Quantity, known: list[Known]) -> bool:
    for k in known:
        crossing = k.measure is not None and {quantity.unit, k.measure.unit} == {"years", "time"}
        if (
            k.measure is not None
            and not crossing
            and not same_measure(quantity.measure, k.measure, loose=k.loose)
        ):
            continue
        if any(_same_value(quantity, c, k) for c in quantity.candidates):
            return True
    return False


def numbers_grounded(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, bullet in enumerate(draft.bullets):
        cited = cited_items(bullet.source_item_ids, items)
        tags = [tag for item in cited for tag in item.tags]
        known = [k for item in cited for k in known_quantities(item)]
        missing = [q for q in quantities(bullet.text, tags) if not _grounded(q, known)]
        if missing:
            numbers = ", ".join(dict.fromkeys(f"{q.written!r} ({q.unit})" for q in missing))
            findings.append(
                Finding(
                    NAME,
                    index,
                    "block",
                    f"the bullet states {numbers}, which the cited items do not contain "
                    "(not with that value and unit, in their text or metrics)",
                )
            )
    return findings
