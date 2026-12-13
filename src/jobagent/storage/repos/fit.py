"""Requirements, roles and fit assessments. Functions take a Connection; callers own the
transaction."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Connection, insert, select

from jobagent.core.fit import IdentifiedRequirement, Match, RoleItem
from jobagent.core.requirements import Requirement
from jobagent.storage.tables import (
    experience_item,
    fit_assessment,
    job_posting,
    job_requirement,
    requirement_match,
)


def posting_exists(conn: Connection, posting_id: int) -> bool:
    return (
        conn.execute(select(job_posting.c.id).where(job_posting.c.id == posting_id)).first()
        is not None
    )


def list_requirements(conn: Connection, posting_id: int) -> list[IdentifiedRequirement]:
    """The posting's stored (already verified) requirements, in the order they were stored."""
    rows = conn.execute(
        select(job_requirement)
        .where(job_requirement.c.posting_id == posting_id)
        .order_by(job_requirement.c.id)
    ).mappings()
    return [
        IdentifiedRequirement(
            row["id"],
            Requirement(
                text=row["text"],
                source_span=row["source_span"],
                type=row["type"],
                category=row["category"],
                years_min=None if row["years_min"] is None else float(row["years_min"]),
            ),
        )
        for row in rows
    ]


def list_roles(conn: Connection, *, include_private: bool) -> list[RoleItem]:
    """Active work roles with a start date, for years and the career window."""
    statement = select(
        experience_item.c.id,
        experience_item.c.tags,
        experience_item.c.org,
        experience_item.c.period_start,
        experience_item.c.period_end,
        experience_item.c.counts_toward_tenure,
    ).where(
        experience_item.c.active.is_(True),
        experience_item.c.kind == "role",
        experience_item.c.period_start.is_not(None),
    )
    if not include_private:
        statement = statement.where(experience_item.c.visibility == "public")
    return [
        RoleItem(
            row.id,
            tuple(row.tags),
            row.period_start,
            row.period_end,
            row.org,
            row.counts_toward_tenure,
        )
        for row in conn.execute(
            statement.order_by(experience_item.c.period_start, experience_item.c.id)
        )
    ]


@dataclass(frozen=True, slots=True)
class StoredMatch:
    requirement_id: int
    verdict: str
    evidence_item_ids: tuple[str, ...]
    reason: str


def insert_assessment(
    conn: Connection,
    posting_id: int,
    *,
    overall_score: int,
    recommendation: str,
    summary: str,
    window: str,
    recent_years: Decimal,
    total_years: Decimal,
    model: str,
    prompt_version: str,
    used_private: bool,
    matches: tuple[Match, ...],
) -> int:
    """Insert one assessment with its requirement matches; returns the assessment id.

    ``used_private``: private experience items were in view when it was made."""
    assessment_id = conn.execute(
        insert(fit_assessment)
        .values(
            posting_id=posting_id,
            overall_score=overall_score,
            recommendation=recommendation,
            recruiter_summary=summary,
            career_window=window,
            recent_years=recent_years,
            total_years=total_years,
            model=model,
            prompt_version=prompt_version,
            used_private=used_private,
        )
        .returning(fit_assessment.c.id)
    ).scalar_one()
    if matches:
        conn.execute(
            insert(requirement_match),
            [
                {
                    "assessment_id": assessment_id,
                    "requirement_id": m.requirement_id,
                    "verdict": m.verdict,
                    "evidence_item_ids": list(m.evidence_item_ids),
                    "reason": m.reason,
                }
                for m in matches
            ],
        )
    return assessment_id


def list_matches(conn: Connection, assessment_id: int) -> list[StoredMatch]:
    rows = conn.execute(
        select(requirement_match)
        .where(requirement_match.c.assessment_id == assessment_id)
        .order_by(requirement_match.c.requirement_id)
    ).mappings()
    return [
        StoredMatch(r["requirement_id"], r["verdict"], tuple(r["evidence_item_ids"]), r["reason"])
        for r in rows
    ]


def latest_assessment_id(conn: Connection, posting_id: int) -> int | None:
    return conn.execute(
        select(fit_assessment.c.id)
        .where(fit_assessment.c.posting_id == posting_id)
        .order_by(fit_assessment.c.id.desc())
        .limit(1)
    ).scalar()


def latest_assessment_window(conn: Connection, posting_id: int) -> tuple[int, str] | None:
    """(assessment id, career window) of the posting's newest assessment, or None."""
    row = conn.execute(
        select(fit_assessment.c.id, fit_assessment.c.career_window)
        .where(fit_assessment.c.posting_id == posting_id)
        .order_by(fit_assessment.c.id.desc())
        .limit(1)
    ).first()
    return None if row is None else (int(row[0]), str(row[1]))
