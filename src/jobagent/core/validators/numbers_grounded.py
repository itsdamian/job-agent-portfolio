"""numbers_grounded: every number in a bullet appears, for the same kind of thing, in the text or
metrics of a cited item.

Reuses the number reading of the experience lint (core/experience.py), so the rules that
admitted a number into the database are the rules that check it on the resume: ``1,000``,
``30%``, ``3x``, ``10k``, decimals, fractions, full-width digits; years are skipped only in
the four unmistakable year forms (``2000 users`` is a count); the years of a cited item's
period count as known numbers. Chinese numerals (三年, 兩百人, 百分之三十, 十分之三), English
number words (twelve engineers, three years, twenty percent, team of five) and multiples
(doubled, tripled, halved) are read too.

A number is compared with its unit: percent, time (ms, seconds, hours ...), multiple (3x, 3倍),
years, people, or a plain count (see ``units``). "team of 3" does not ground "3 years", and
"30 ms" does not ground "30%".
"""

import math
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from jobagent.core.experience import ExperienceItem, scan_numbers

from .numbers import cjk_quantities
from .types import Context, Finding, ResumeDraft, SourceItems, cited_items
from .units import UnitClass, classify, key_hint, word_quantities

NAME = "numbers_grounded"


@dataclass(frozen=True, slots=True)
class Quantity:
    written: str
    candidates: list[float]
    unit: UnitClass


@dataclass(frozen=True, slots=True)
class Known:
    value: float
    units: frozenset[str] | None  # None: any kind of thing


def quantities(text: str, tags: list[str]) -> list[Quantity]:
    folded = unicodedata.normalize("NFKC", text)
    found = [
        Quantity(q.written, q.candidates, classify(folded, q))
        for q in scan_numbers(folded, tags=tags)
    ]
    found += [Quantity(w, v, u) for w, v, u in cjk_quantities(folded)]
    found += [Quantity(w, v, u) for w, v, u in word_quantities(folded)]
    return found


def _metric_values(metrics: Mapping[str, Any]) -> list[tuple[float, UnitClass | None]]:
    values: list[tuple[float, UnitClass | None]] = []
    for key, value in metrics.items():
        for entry in value if isinstance(value, list) else [value]:
            if isinstance(entry, int | float) and not isinstance(entry, bool):
                values.append((float(entry), key_hint(key)))
    return values


def known_quantities(item: ExperienceItem) -> list[Known]:
    """What an item states: its text (with kinds), its metrics (kind from the same value in the
    text, else from the metric's name, else any) and the years of its period (any kind)."""
    from_text = quantities(item.text, item.tags)
    known = [Known(c, frozenset({q.unit})) for q in from_text for c in q.candidates]
    for value, hint in _metric_values(item.metrics):
        units = {q.unit for q in from_text for c in q.candidates if math.isclose(c, value)}
        if hint:
            units.add(hint)
        known.append(Known(value, frozenset(units) if units else None))
    known.extend(
        Known(float(d.year), None) for d in (item.period_start, item.period_end) if d is not None
    )
    return known


def _grounded(quantity: Quantity, known: list[Known]) -> bool:
    return any(
        math.isclose(candidate, k.value, rel_tol=1e-9, abs_tol=1e-9)
        and (k.units is None or quantity.unit in k.units)
        for candidate in quantity.candidates
        for k in known
    )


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
