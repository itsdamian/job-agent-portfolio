"""Reciprocal Rank Fusion (plan D3): combine ranked lists using ranks only.

``score(d) = sum over routes of 1 / (c + rank_route(d))`` with 1-based ranks. Because only
ranks matter, the lexical (ts_rank_cd) and vector (cosine) scores never need to share a scale.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

DEFAULT_C = 60


@dataclass(frozen=True)
class Fused:
    """One fused result: its RRF score and its 1-based rank in each route it appeared in."""

    id: str
    score: float
    ranks: Mapping[str, int] = field(default_factory=dict)


def rrf(rankings: Mapping[str, Sequence[str]], k: int, c: int = DEFAULT_C) -> list[Fused]:
    """Fuse ``{route: [id, ...]}`` (best first) and return the top ``k``.

    Ties are broken by the best single-route rank, then by id, so the order is deterministic.
    An id repeated within one route counts only at its first (best) position.
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    if c < 0:
        raise ValueError("c must not be negative")
    ranks: dict[str, dict[str, int]] = {}
    for route, ids in rankings.items():
        for position, item_id in enumerate(ids, start=1):
            ranks.setdefault(item_id, {}).setdefault(route, position)
    fused = [
        Fused(item_id, sum(1.0 / (c + r) for r in by_route.values()), dict(by_route))
        for item_id, by_route in ranks.items()
    ]
    fused.sort(key=lambda f: (-f.score, min(f.ranks.values()), f.id))
    return fused[:k]
