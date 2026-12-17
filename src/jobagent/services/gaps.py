"""Gap statistics: what the postings ask for that the experience does not show (P8-2).

Built from the stored fit assessments, newest one per posting. A requirement counts as a gap when
its verdict is ``gap``; location and visa requirements are never scored (nobody has checked them),
so they are left out. The report is a summary of verdicts and requirement wording only: it never
carries experience item text.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import Engine, text

from jobagent.core.fit import UNCHECKED_CATEGORIES

VERDICTS = ("met", "partial", "gap")


@dataclass(frozen=True, slots=True)
class GapRow:
    """One scored requirement of one posting's newest assessment."""

    posting_id: int
    requirement: str
    category: str
    type: str  # hard | preferred
    verdict: str


@dataclass(frozen=True, slots=True)
class TopGap:
    requirement: str
    postings: int  # how many postings leave it as a gap
    hard: int  # of those, how many call it a hard requirement
    category: str


@dataclass(frozen=True, slots=True)
class GapReport:
    assessed_postings: int
    verdicts: dict[str, int]
    by_category: dict[str, dict[str, int]]
    top_gaps: list[TopGap] = field(default_factory=list)


def _norm(requirement: str) -> str:
    return " ".join(requirement.split()).casefold()


def aggregate(rows: Iterable[GapRow], *, limit: int = 10) -> GapReport:
    """Counts by verdict and category, and the requirements missed by the most postings."""
    rows = [r for r in rows if r.category not in UNCHECKED_CATEGORIES and r.verdict in VERDICTS]
    verdicts = dict.fromkeys(VERDICTS, 0)
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(VERDICTS, 0))
    missed: dict[str, dict[str, object]] = {}
    for r in rows:
        verdicts[r.verdict] += 1
        by_category[r.category][r.verdict] += 1
        if r.verdict != "gap":
            continue
        entry = missed.setdefault(
            _norm(r.requirement),
            {"text": r.requirement, "category": r.category, "postings": set(), "hard": set()},
        )
        entry["postings"].add(r.posting_id)  # type: ignore[attr-defined]
        if r.type == "hard":
            entry["hard"].add(r.posting_id)  # type: ignore[attr-defined]
    ranked = sorted(
        missed.values(),
        key=lambda e: (-len(e["postings"]), -len(e["hard"]), str(e["text"]).casefold()),  # type: ignore[arg-type]
    )
    top = [
        TopGap(str(e["text"]), len(e["postings"]), len(e["hard"]), str(e["category"]))  # type: ignore[arg-type]
        for e in ranked[:limit]
    ]
    return GapReport(
        assessed_postings=len({r.posting_id for r in rows}),
        verdicts=verdicts,
        by_category={k: by_category[k] for k in sorted(by_category)},
        top_gaps=top,
    )


def gap_report(engine: Engine, *, include_private: bool, limit: int = 10) -> GapReport:
    """The report over every posting's newest assessment. Assessments made with private items in
    view are left out unless ``include_private`` (demo mode never includes them)."""
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT a.posting_id, r.text, r.category, r.type, m.verdict "
                "FROM (SELECT DISTINCT ON (posting_id) id, posting_id, used_private "
                "      FROM fit_assessment ORDER BY posting_id, id DESC) a "
                "JOIN requirement_match m ON m.assessment_id = a.id "
                "JOIN job_requirement r ON r.id = m.requirement_id "
                "WHERE (:private OR NOT a.used_private)"
            ),
            {"private": include_private},
        ).all()
    return aggregate((GapRow(*row) for row in rows), limit=limit)
