"""numbers_grounded: every number in a bullet appears in the text or metrics of a cited item.

Reuses the number reading of the experience lint (core/experience.py), so the rules that
admitted a number into the database are the rules that check it on the resume: ``1,000``,
``30%``, ``3x``, ``10k``, decimals, fractions, full-width digits; years are skipped only in
the four unmistakable year forms (``2000 users`` is a count); the years of a cited item's
period count as known numbers. Chinese numerals (三年, 十二個月,
兩百人, 百分之三十) are converted and compared the same way. English number words are not read.
"""

import math
import unicodedata

from jobagent.core.experience import ExperienceItem, metric_numbers, numbers_in_text

from .numbers import cjk_numbers
from .types import Context, Finding, ResumeDraft, SourceItems, cited_items

NAME = "numbers_grounded"


def _quantities(text: str, tags: list[str]) -> list[tuple[str, list[float]]]:
    folded = unicodedata.normalize("NFKC", text)
    return [*numbers_in_text(folded, tags=tags), *cjk_numbers(folded)]


def _known_values(item: ExperienceItem) -> list[float]:
    values = metric_numbers(item.metrics)
    # The years of the item's own period are facts of the item: a bullet that names them in a
    # form we do not read as a year ("Python developer, 2019.") is still grounded.
    values.extend(float(d.year) for d in (item.period_start, item.period_end) if d is not None)
    for _, candidates in _quantities(item.text, item.tags):
        values.extend(candidates)
    return values


def numbers_grounded(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, bullet in enumerate(draft.bullets):
        cited = cited_items(bullet.source_item_ids, items)
        tags = [tag for item in cited for tag in item.tags]
        known = [value for item in cited for value in _known_values(item)]
        missing = [
            written
            for written, candidates in _quantities(bullet.text, tags)
            if not any(
                math.isclose(c, k, rel_tol=1e-9, abs_tol=1e-9) for c in candidates for k in known
            )
        ]
        if missing:
            numbers = ", ".join(repr(m) for m in dict.fromkeys(missing))
            findings.append(
                Finding(
                    NAME,
                    index,
                    "block",
                    f"the bullet states {numbers}, which the cited items do not contain "
                    "(neither in their text nor in their metrics)",
                )
            )
    return findings
