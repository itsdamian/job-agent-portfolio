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
    TIME_TOLERANCE,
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


def _metric_values(metrics: Mapping[str, Any]) -> list[tuple[float, Measure | None]]:
    values: list[tuple[float, Measure | None]] = []
    for key, value in metrics.items():
        for entry in value if isinstance(value, list) else [value]:
            if isinstance(entry, int | float) and not isinstance(entry, bool):
                values.append((float(entry), key_measure(key)))
    return values


def known_quantities(item: ExperienceItem) -> list[Known]:
    """What an item states: its text (with kinds), its metrics (kind from the same value in the
    text, else from the metric's name, else any) and the years of its period (any kind)."""
    from_text = quantities(item.text, item.tags)
    known = [Known(c, q.measure) for q in from_text for c in q.candidates]
    for value, hint in _metric_values(item.metrics):
        written = [q.measure for q in from_text for c in q.candidates if math.isclose(c, value)]
        measures = written or ([hint] if hint else [])
        if measures:
            known.extend(Known(value, m, loose=not written) for m in measures)
        else:
            known.append(Known(value, None))
    known.extend(
        Known(float(d.year), None) for d in (item.period_start, item.period_end) if d is not None
    )
    return known


def _same_value(bullet: Quantity, candidate: float, known: Known) -> bool:
    if bullet.measure.unit == "time" and known.measure is not None:
        if bullet.measure.seconds and known.measure.seconds:
            a, b = candidate * bullet.measure.seconds, known.value * known.measure.seconds
            low, high = sorted((a, b))
            return low > 0 and high / low <= TIME_TOLERANCE
    return math.isclose(candidate, known.value, rel_tol=1e-9, abs_tol=1e-9)


def _grounded(quantity: Quantity, known: list[Known]) -> bool:
    for k in known:
        if k.measure is not None and not same_measure(quantity.measure, k.measure, loose=k.loose):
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
