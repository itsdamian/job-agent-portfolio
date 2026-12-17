"""The daily list and one posting's detail (spec 4.1, plan D10)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from jobagent.core.fit import UNCHECKED_CATEGORIES
from jobagent.storage.repos import fit as fit_repo

TRIAGE_STATUSES = ("new", "seen", "shortlisted", "dismissed")
MAX_DAYS = 30
MAX_LIMIT = 500

_LIST_SQL = """
SELECT p.id, p.source, p.url, p.company, p.title, p.location, p.salary_text, p.first_seen_at,
       p.seen_count, p.triage_status, p.jd_status, p.jd_parse_status,
       s.score, s.reason, s.hard_filter_passed, s.hard_filter_reasons, s.matched_item_ids
FROM job_posting p
LEFT JOIN LATERAL (
    SELECT * FROM job_screening s WHERE s.posting_id = p.id ORDER BY s.id DESC LIMIT 1
) s ON true
"""
_ORDER = "ORDER BY (s.score IS NULL), s.score DESC, p.first_seen_at DESC, p.id DESC"


class JobNotFoundError(LookupError):
    """No job posting with that id."""


@dataclass(frozen=True, slots=True)
class MatchedItem:
    id: str
    kind: str
    org: str | None
    tags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Screening:
    score: int
    reason: str | None
    hard_filter_passed: bool
    hard_filter_reasons: tuple[str, ...]
    matched_items: tuple[MatchedItem, ...]


@dataclass(frozen=True, slots=True)
class Job:
    id: int
    source: str
    url: str | None
    company: str
    title: str
    location: str | None
    salary_text: str | None
    first_seen_at: datetime
    seen_count: int
    triage_status: str
    jd_status: str
    jd_parse_status: str
    screening: Screening | None  # None until the first-pass screening has run


@dataclass(frozen=True, slots=True)
class JobList:
    jobs: list[Job]
    filtered_out: int  # hard-filtered postings left out of ``jobs`` (0 when they are included)


def list_jobs(
    engine: Engine,
    *,
    now: datetime,
    days: int = 1,
    min_score: int | None = None,
    include_filtered: bool = False,
    include_dismissed: bool = False,
    triage: Sequence[str] | None = None,
    limit: int = MAX_LIMIT,
    include_private: bool = False,
) -> JobList:
    """Postings first seen in the last ``days`` days, best screening score first (postings not
    screened yet last). Hard-filtered and dismissed postings are left out unless asked for."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days must be between 1 and {MAX_DAYS}")
    if min_score is not None and not 0 <= min_score <= 100:
        raise ValueError("min_score must be between 0 and 100")
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    params: dict[str, Any] = {"since": now - timedelta(days=days), "limit": limit}
    where = ["p.first_seen_at >= :since"]
    if triage:
        bad = [t for t in triage if t not in TRIAGE_STATUSES]
        if bad:
            raise ValueError(f"triage must be among {', '.join(TRIAGE_STATUSES)}")
        where.append("p.triage_status = ANY(:triage)")
        params["triage"] = list(triage)
    elif not include_dismissed:
        where.append("p.triage_status <> 'dismissed'")
    if min_score is not None:
        where.append("s.score >= :min_score")
        params["min_score"] = min_score
    base = " AND ".join(where)
    shown = base if include_filtered else base + " AND s.hard_filter_passed IS NOT FALSE"
    with engine.connect() as conn:
        rows = conn.execute(text(f"{_LIST_SQL} WHERE {shown} {_ORDER} LIMIT :limit"), params).all()
        hidden = 0
        if not include_filtered:
            counted = f"{_LIST_SQL} WHERE {base} AND s.hard_filter_passed IS FALSE"
            hidden = conn.execute(text(f"SELECT count(*) FROM ({counted}) q"), params).scalar_one()
        items = _items(conn, [r for row in rows for r in row[16] or []], include_private)
    return JobList([_job(row, items) for row in rows], int(hidden))


def get_job(engine: Engine, posting_id: int, *, include_private: bool = False) -> Job:
    with engine.connect() as conn:
        row = conn.execute(text(f"{_LIST_SQL} WHERE p.id = :id"), {"id": posting_id}).first()
        if row is None:
            raise JobNotFoundError(f"no job posting with id {posting_id}")
        items = _items(conn, list(row[16] or []), include_private)
    return _job(row, items)


def set_triage(
    engine: Engine, posting_id: int, status: str, *, include_private: bool = False
) -> Job:
    if status not in TRIAGE_STATUSES:
        raise ValueError(f"triage_status must be one of {', '.join(TRIAGE_STATUSES)}")
    with engine.begin() as conn:
        updated = conn.execute(
            text("UPDATE job_posting SET triage_status = :s WHERE id = :id RETURNING id"),
            {"s": status, "id": posting_id},
        ).first()
    if updated is None:
        raise JobNotFoundError(f"no job posting with id {posting_id}")
    return get_job(engine, posting_id, include_private=include_private)


@dataclass(frozen=True, slots=True)
class RequirementView:
    id: int
    text: str
    source_span: str
    type: str
    category: str
    years_min: float | None


@dataclass(frozen=True, slots=True)
class MatchView:
    requirement_id: int
    verdict: str
    evidence_item_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class AssessmentView:
    id: int
    overall_score: int
    recommendation: str
    recruiter_summary: str
    career_window: str
    recent_years: float
    total_years: float
    created_at: datetime
    matches: tuple[MatchView, ...]
    manual_checks: tuple[int, ...]  # location / visa requirement ids: nobody has checked them


@dataclass(frozen=True, slots=True)
class JobDetail:
    job: Job
    requirements: tuple[RequirementView, ...]
    parse_issues: tuple[dict[str, Any], ...]
    assessment: AssessmentView | None = None
    has_jd: bool = False
    assessment_withheld: bool = False  # demo mode hid an assessment made with private items


def get_job_detail(engine: Engine, posting_id: int, *, include_private: bool = False) -> JobDetail:
    """The posting with its parsed requirements, the parse issues and the latest assessment
    with its gap matrix."""
    job = get_job(engine, posting_id, include_private=include_private)
    with engine.connect() as conn:
        issues = conn.execute(
            text("SELECT jd_parse_issues, jd_text IS NOT NULL FROM job_posting WHERE id = :id"),
            {"id": posting_id},
        ).one()
        requirements = tuple(
            RequirementView(
                r.id,
                r.requirement.text,
                r.requirement.source_span,
                r.requirement.type,
                r.requirement.category,
                r.requirement.years_min,
            )
            for r in fit_repo.list_requirements(conn, posting_id)
        )
        assessment, withheld = _latest_assessment(conn, posting_id, requirements, include_private)
    return JobDetail(
        job, requirements, tuple(issues[0] or ()), assessment, bool(issues[1]), withheld
    )


def _latest_assessment(
    conn, posting_id: int, requirements: tuple[RequirementView, ...], include_private: bool
) -> tuple[AssessmentView | None, bool]:
    """The newest assessment, and whether it was left out. One made with private items in view
    (``used_private``) can carry their influence in its score, years and wording, and prose
    cannot be filtered line by line, so demo mode hides it whole."""
    row = conn.execute(
        text(
            "SELECT id, overall_score, recommendation, recruiter_summary, career_window, "
            "recent_years, total_years, created_at, used_private FROM fit_assessment "
            "WHERE posting_id = :p ORDER BY id DESC LIMIT 1"
        ),
        {"p": posting_id},
    ).first()
    if row is None:
        return None, False
    if row.used_private and not include_private:
        return None, True
    matches = tuple(
        MatchView(m.requirement_id, m.verdict, m.evidence_item_ids, m.reason)
        for m in fit_repo.list_matches(conn, row.id)
    )
    checks = tuple(r.id for r in requirements if r.category in UNCHECKED_CATEGORIES)
    view = AssessmentView(
        row.id,
        row.overall_score,
        row.recommendation,
        row.recruiter_summary,
        row.career_window,
        float(row.recent_years),
        float(row.total_years),
        row.created_at,
        matches,
        checks,
    )
    return view, False


def _items(conn, ids: list[str], include_private: bool) -> dict[str, MatchedItem]:
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    visibility = "" if include_private else " AND visibility = 'public'"
    rows = conn.execute(
        text(f"SELECT id, kind, org, tags FROM experience_item WHERE id = ANY(:ids){visibility}"),
        {"ids": wanted},
    )
    return {r.id: MatchedItem(r.id, r.kind, r.org, tuple(r.tags)) for r in rows}


def _job(row, items: dict[str, MatchedItem]) -> Job:
    screening = None
    if row.score is not None:
        screening = Screening(
            row.score,
            row.reason,
            row.hard_filter_passed,
            tuple(row.hard_filter_reasons or ()),
            tuple(items[i] for i in (row.matched_item_ids or ()) if i in items),
        )
    return Job(
        row.id,
        row.source,
        row.url,
        row.company,
        row.title,
        row.location,
        row.salary_text,
        row.first_seen_at,
        row.seen_count,
        row.triage_status,
        row.jd_status,
        row.jd_parse_status,
        screening,
    )


def create_manual_posting(engine: Engine, *, company: str, title: str) -> tuple[int, bool]:
    """A posting typed in by a person (not from an alert email), already a candidate. Returns its id
    and whether it was new: the same company and title again gives the posting that exists."""
    from jobagent.core.dedupe import dedupe_key

    company, title = " ".join(company.split()), " ".join(title.split())
    if not company or not title:
        raise ValueError("company and title must not be empty")
    if len(company) > 200 or len(title) > 200:
        raise ValueError("company and title are at most 200 characters")
    key = dedupe_key(company, title) or f"{company}|{title}".casefold()
    with engine.begin() as conn:
        # the key is not unique in the table: one creator per key at a time
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"manual:{key}"})
        existing = conn.execute(
            text("SELECT id FROM job_posting WHERE dedupe_key = :k ORDER BY id LIMIT 1"), {"k": key}
        ).scalar()
        if existing is not None:
            return int(existing), False
        new = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, triage_status) "
                "VALUES ('manual', :c, :t, :k, 'shortlisted') RETURNING id"
            ),
            {"c": company, "t": title, "k": key},
        ).scalar_one()
    return int(new), True


def discard_new_manual_posting(engine: Engine, posting_id: int) -> None:
    """Remove a posting this process just created and has not used (no job description, nothing
    attached): a refused request must not leave an empty candidate behind."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM job_posting WHERE id = :i AND source = 'manual' AND jd_text IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM resume_version WHERE posting_id = :i)"
            ),
            {"i": posting_id},
        )


@dataclass(frozen=True, slots=True)
class PostingState:
    triage: str
    jd_text: str | None
    parse_status: str
    has_assessment: bool


def posting_state(engine: Engine, posting_id: int) -> PostingState:
    """What the tools need to decide whether a step may run on a posting."""
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT triage_status, jd_text, jd_parse_status, EXISTS (SELECT 1 FROM "
                "fit_assessment a WHERE a.posting_id = p.id) FROM job_posting p WHERE p.id = :i"
            ),
            {"i": posting_id},
        ).first()
    if row is None:
        raise JobNotFoundError(f"no job posting with id {posting_id}")
    return PostingState(row[0], row[1], row[2], bool(row[3]))


def make_candidate(engine: Engine, posting_id: int) -> None:
    """A posting a person chose to work on becomes a candidate. One they dismissed stays
    dismissed: it has to be put back deliberately (in the web app)."""
    with engine.begin() as conn:
        state = conn.execute(
            text("SELECT triage_status FROM job_posting WHERE id = :i FOR UPDATE"),
            {"i": posting_id},
        ).scalar()
        if state is None:
            raise JobNotFoundError(f"no job posting with id {posting_id}")
        if state == "dismissed":
            raise ValueError(
                "this posting was dismissed; put it back in the candidates in the web app first"
            )
        if state != "shortlisted":
            conn.execute(
                text("UPDATE job_posting SET triage_status = 'shortlisted' WHERE id = :i"),
                {"i": posting_id},
            )
