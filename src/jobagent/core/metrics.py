"""Ranking metrics (spec R5.2). Pure functions over a ranked id list and graded relevance.

``relevant`` maps item id to its grade: 2 (answers the query), 1 (partly). Ids not listed are
irrelevant. A query with no relevant item has no recall, reciprocal rank or nDCG (None): it is
scored by the false-recall rate instead.
"""

import math
from collections.abc import Mapping, Sequence


def recall_at_k(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float | None:
    wanted = {i for i, grade in relevant.items() if grade > 0}
    if not wanted:
        return None
    return len(wanted & set(ranked[:k])) / len(wanted)


def reciprocal_rank(ranked: Sequence[str], relevant: Mapping[str, int]) -> float | None:
    if not any(grade > 0 for grade in relevant.values()):
        return None
    for position, item_id in enumerate(ranked, start=1):
        if relevant.get(item_id, 0) > 0:
            return 1.0 / position
    return 0.0


def _dcg(grades: Sequence[int]) -> float:
    return sum((2**g - 1) / math.log2(position + 1) for position, g in enumerate(grades, start=1))


def ndcg_at_k(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float | None:
    best = _dcg(sorted((g for g in relevant.values() if g > 0), reverse=True)[:k])
    if best == 0:
        return None
    return _dcg([relevant.get(item_id, 0) for item_id in ranked[:k]]) / best


def mean(values: Sequence[float | None]) -> float | None:
    """The mean of the defined values, None if there is none."""
    defined = [v for v in values if v is not None]
    return sum(defined) / len(defined) if defined else None


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct / 100 * len(ordered)) - 1)]
