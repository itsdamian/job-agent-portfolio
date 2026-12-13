"""Marking a posting as applied or not: date, note and the resume snapshot used (P5-3)."""

import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from sqlalchemy import Engine, text

Status = Literal["applied", "preparing"]


class ApplicationError(ValueError):
    """The request is refused; the message says why (ValueError: the API reports it as 422)."""


class PostingMissingError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class Application:
    posting_id: int
    status: str
    applied_on: date | None
    note: str | None
    resume_version_id: int | None
    score_at_apply: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class AppliedEntry:
    """One line of the application history."""

    posting_id: int
    company: str
    title: str
    applied_on: date | None
    note: str | None
    resume_version_id: int | None
    score_at_apply: dict[str, Any] | None


def _score_now(conn: Any, posting_id: int) -> dict[str, Any]:
    """The scores as they stand now: the screening score and the latest fit assessment."""
    screening = conn.execute(
        text("SELECT score, hard_filter_passed FROM job_screening WHERE posting_id = :p"),
        {"p": posting_id},
    ).first()
    assessment = conn.execute(
        text(
            "SELECT id, overall_score, recommendation, model, created_at, used_private "
            "FROM fit_assessment WHERE posting_id = :p ORDER BY id DESC LIMIT 1"
        ),
        {"p": posting_id},
    ).first()
    return {
        "screening_score": None if screening is None else screening[0],
        "hard_filter_passed": None if screening is None else screening[1],
        "assessment": None
        if assessment is None
        else {
            "id": assessment[0],
            "overall_score": assessment[1],
            "recommendation": assessment[2],
            "model": assessment[3],
            "assessed_at": assessment[4].isoformat(),
            "used_private": assessment[5],
        },
    }


def get(engine: Engine, posting_id: int) -> Application | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT status, applied_on, notes, resume_version_id, score_at_apply "
                "FROM application "
                "WHERE posting_id = :p ORDER BY id DESC LIMIT 1"
            ),
            {"p": posting_id},
        ).first()
    return None if row is None else Application(posting_id, row[0], row[1], row[2], row[3], row[4])


def put(
    engine: Engine,
    posting_id: int,
    *,
    status: Status,
    applied_on: date | None,
    note: str | None,
    resume_version_id: int | None,
    today: date,
) -> Application:
    """Create or update the posting's application. ``applied`` needs a date (today by default);
    going back to ``preparing`` clears it. A snapshot must be an approved one of this posting."""
    if status not in ("applied", "preparing"):
        raise ApplicationError("status must be applied or preparing")
    if status == "preparing":
        applied_on = None
    elif applied_on is None:
        applied_on = today
    elif applied_on > today:
        raise ApplicationError("applied_on cannot be in the future")
    note = (note or "").strip() or None
    if note and len(note) > 2000:
        raise ApplicationError("the note is at most 2000 characters")
    with engine.begin() as conn:
        if (
            conn.execute(text("SELECT 1 FROM job_posting WHERE id = :p"), {"p": posting_id}).first()
            is None
        ):
            raise PostingMissingError(f"no job posting with id {posting_id}")
        if resume_version_id is not None:
            ok = conn.execute(
                text(
                    "SELECT 1 FROM resume_version WHERE id = :r AND posting_id = :p "
                    "AND status = 'approved'"
                ),
                {"r": resume_version_id, "p": posting_id},
            ).first()
            if ok is None:
                raise ApplicationError(
                    "resume_version_id must be an approved snapshot of this posting"
                )
        existing = conn.execute(
            text(
                "SELECT id, status, resume_version_id, score_at_apply FROM application "
                "WHERE posting_id = :p ORDER BY id DESC LIMIT 1 FOR UPDATE"
            ),
            {"p": posting_id},
        ).first()
        if (
            status == "applied"
            and resume_version_id is None
            and (existing is None or existing[1] != "applied")
        ):
            # the resume that was used is, unless said otherwise, the newest approved one
            resume_version_id = conn.execute(
                text(
                    "SELECT id FROM resume_version WHERE posting_id = :p AND status = 'approved' "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"p": posting_id},
            ).scalar()
        elif status == "applied" and resume_version_id is None and existing is not None:
            resume_version_id = existing[2]
        # The score the AI gave is frozen the moment the posting is marked applied (and again if it
        # is unmarked and marked later); editing the date or the note afterwards keeps it.
        score = (
            existing[3] if existing and existing[1] == "applied" and status == "applied" else None
        )
        if status == "applied" and score is None:
            score = _score_now(conn, posting_id)
        if status == "preparing":
            score = None
        values = {
            "p": posting_id, "s": status, "d": applied_on, "n": note, "r": resume_version_id,
            "sc": None if score is None else json.dumps(score),
        }  # fmt: skip
        if existing is None:
            conn.execute(
                text(
                    "INSERT INTO application (posting_id, status, applied_on, notes, "
                    "resume_version_id, score_at_apply) "
                    "VALUES (:p, :s, :d, :n, :r, CAST(:sc AS jsonb))"
                ),
                values,
            )
        else:
            conn.execute(
                text(
                    "UPDATE application SET status = :s, applied_on = :d, notes = :n, "
                    "resume_version_id = :r, score_at_apply = CAST(:sc AS jsonb), "
                    "updated_at = now() WHERE id = :i"
                ),
                {**values, "i": existing[0]},
            )
    return Application(posting_id, status, applied_on, note, resume_version_id, score)


def list_applied(engine: Engine) -> list[AppliedEntry]:
    """Everything marked applied, newest first: the application history."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT a.posting_id, p.company, p.title, a.applied_on, a.notes, "
                "a.resume_version_id, a.score_at_apply FROM application a "
                "JOIN job_posting p ON p.id = a.posting_id WHERE a.status = 'applied' "
                "ORDER BY a.applied_on DESC NULLS LAST, a.id DESC"
            )
        ).all()
    return [AppliedEntry(*r) for r in rows]
