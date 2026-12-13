"""Marking a posting as applied or not: date, note and the resume snapshot used (P5-3)."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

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


def get(engine: Engine, posting_id: int) -> Application | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT status, applied_on, notes, resume_version_id FROM application "
                "WHERE posting_id = :p ORDER BY id DESC LIMIT 1"
            ),
            {"p": posting_id},
        ).first()
    return None if row is None else Application(posting_id, row[0], row[1], row[2], row[3])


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
                "SELECT id FROM application WHERE posting_id = :p "
                "ORDER BY id DESC LIMIT 1 FOR UPDATE"
            ),
            {"p": posting_id},
        ).scalar()
        values = {
            "p": posting_id,
            "s": status,
            "d": applied_on,
            "n": note,
            "r": resume_version_id,
        }
        if existing is None:
            conn.execute(
                text(
                    "INSERT INTO application (posting_id, status, applied_on, notes, "
                    "resume_version_id) VALUES (:p, :s, :d, :n, :r)"
                ),
                values,
            )
        else:
            conn.execute(
                text(
                    "UPDATE application SET status = :s, applied_on = :d, notes = :n, "
                    "resume_version_id = :r, updated_at = now() WHERE id = :i"
                ),
                {**values, "i": existing},
            )
    return Application(posting_id, status, applied_on, note, resume_version_id)
