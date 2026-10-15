"""A posting's pasted job description and its parsed requirements. Functions take a
Connection; callers own the transaction."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from jobagent.core.fit import IdentifiedRequirement
from jobagent.core.requirements import Requirement
from jobagent.storage.repos.fit import list_requirements
from jobagent.storage.tables import fit_assessment, job_posting, job_requirement


@dataclass(frozen=True, slots=True)
class PostingJD:
    id: int
    company: str
    title: str
    jd_text: str | None
    jd_status: str
    jd_parse_status: str
    jd_parse_issues: list[dict[str, Any]]


def get_posting(conn: Connection, posting_id: int) -> PostingJD | None:
    row = conn.execute(select(job_posting).where(job_posting.c.id == posting_id)).mappings().first()
    if row is None:
        return None
    return PostingJD(
        row["id"],
        row["company"],
        row["title"],
        row["jd_text"],
        row["jd_status"],
        row["jd_parse_status"],
        list(row["jd_parse_issues"]),
    )


def save_jd(conn: Connection, posting_id: int, jd_text: str) -> bool:
    """Store the pasted JD; True if it differs from the one stored before.

    A different JD invalidates everything derived from the old one, so in the same
    transaction its requirements and assessments (and their matches) are deleted and the
    parse status goes back to pending. If the parse then fails, the posting holds the new JD
    and nothing from the old one. Pasting the same text again changes nothing.
    """
    current = conn.execute(
        select(job_posting.c.jd_text).where(job_posting.c.id == posting_id).with_for_update()
    ).scalar_one()
    if current == jd_text:
        return False
    conn.execute(delete(fit_assessment).where(fit_assessment.c.posting_id == posting_id))
    conn.execute(delete(job_requirement).where(job_requirement.c.posting_id == posting_id))
    conn.execute(
        update(job_posting)
        .where(job_posting.c.id == posting_id)
        .values(jd_text=jd_text, jd_status="full", jd_parse_status="pending", jd_parse_issues=[])
    )
    return True


class JDChangedError(Exception):
    """The posting's JD was replaced while this one was being parsed."""


def replace_requirements(
    conn: Connection,
    posting_id: int,
    requirements: Sequence[Requirement],
    *,
    parsed_jd_text: str,
    parse_status: str,
    issues: list[dict[str, Any]],
) -> list[IdentifiedRequirement]:
    """Replace the posting's requirements with ``requirements`` (already verified) and record
    the parse outcome, all in the caller's transaction.

    Requirements belong to one JD, so a new JD also removes the posting's earlier
    assessments (their matches point at the removed requirements). If another paste replaced
    the JD in the meantime (``parsed_jd_text`` is no longer the stored one) nothing is changed
    and JDChangedError is raised: the newer paste owns the requirements.
    """
    current = conn.execute(
        select(job_posting.c.jd_text).where(job_posting.c.id == posting_id).with_for_update()
    ).scalar_one()
    if current != parsed_jd_text:
        raise JDChangedError("the job description was replaced while it was being parsed")
    conn.execute(delete(fit_assessment).where(fit_assessment.c.posting_id == posting_id))
    conn.execute(delete(job_requirement).where(job_requirement.c.posting_id == posting_id))
    if requirements:
        conn.execute(
            insert(job_requirement),
            [
                {
                    "posting_id": posting_id,
                    "text": r.text,
                    "source_span": r.source_span,
                    "type": r.type,
                    "category": r.category,
                    "years_min": r.years_min,
                }
                for r in requirements
            ],
        )
    conn.execute(
        update(job_posting)
        .where(job_posting.c.id == posting_id)
        .values(
            jd_parse_status=parse_status,
            jd_parse_issues=issues,
        )
    )
    return list_requirements(conn, posting_id)


def accept_requirements(conn: Connection, posting_id: int) -> str:
    """A person accepts the verified part of a ``needs_review`` parse: the status becomes
    ``parsed`` (the issues stay as the record of what was refused). Returns "accepted",
    "not_in_review" or "no_requirements"; nothing changes unless it is "accepted"."""
    status = conn.execute(
        select(job_posting.c.jd_parse_status)
        .where(job_posting.c.id == posting_id)
        .with_for_update()
    ).scalar_one()
    if status != "needs_review":
        return "not_in_review"
    stored = conn.execute(
        select(job_requirement.c.id).where(job_requirement.c.posting_id == posting_id).limit(1)
    ).first()
    if stored is None:
        return "no_requirements"
    conn.execute(
        update(job_posting).where(job_posting.c.id == posting_id).values(jd_parse_status="parsed")
    )
    return "accepted"
