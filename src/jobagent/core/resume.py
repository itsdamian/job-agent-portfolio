"""The content of a one-page resume: the single source the validators, the PDF and the DOCX all read.

Nothing here knows about Typst, Word or the database. ``ResumeContent`` is what the draft node
writes and the person may edit; ``to_draft`` is the view the validators check. The PDF and the DOCX
are both rendered from the same validated object, so they cannot say different things (R10.12).
"""

import hashlib
import json
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jobagent.core.validators.types import Bullet, ResumeDraft, RoleHeading

# The limits keep the page one page long and the input small; they are also what an edit is held to.
MAX_BULLET_CHARS = 240
MAX_ENTRIES = 6
MAX_BULLETS_PER_ENTRY = 6
MAX_SKILLS = 24
MAX_CONTACT = 5
MAX_SOURCES_PER_BULLET = 8

CareerWindow = Literal["recent_only", "full_history"]


def _clean(value: str) -> str:
    """One line, normalised, no control characters (a stray newline or NUL would break the PDF)."""
    text = unicodedata.normalize("NFC", value)
    text = "".join(" " if unicodedata.category(c) in {"Cc", "Zl", "Zp"} else c for c in text)
    return " ".join(text.split())


class ResumeBullet(BaseModel):
    """One line of the experience: its text and the experience items it is taken from."""

    model_config = ConfigDict(frozen=True)

    text: str = Field(min_length=1, max_length=MAX_BULLET_CHARS)
    source_item_ids: tuple[str, ...] = Field(min_length=1, max_length=MAX_SOURCES_PER_BULLET)

    _tidy = field_validator("text", mode="after")(_clean)

    @model_validator(mode="after")
    def _not_blank(self) -> "ResumeBullet":
        if not self.text:
            raise ValueError("a bullet cannot be empty")
        return self


class ResumeEntry(BaseModel):
    """A role, a project or a school: its heading and the bullets under it."""

    model_config = ConfigDict(frozen=True)

    title: str = Field(min_length=1, max_length=120)
    organisation: str | None = Field(default=None, max_length=120)
    period: str | None = Field(default=None, max_length=40)  # as printed: "2021 - 2023"
    bullets: tuple[ResumeBullet, ...] = Field(default=(), max_length=MAX_BULLETS_PER_ENTRY)

    @field_validator("title", "organisation", "period", mode="after")
    @classmethod
    def _tidy(cls, value: str | None) -> str | None:
        return None if value is None else (_clean(value) or None)

    @model_validator(mode="after")
    def _has_title(self) -> "ResumeEntry":
        if not self.title:
            raise ValueError("an entry needs a title")
        return self


class ResumeContent(BaseModel):
    """Everything printed on the page, in print order."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1, max_length=80)
    contact: tuple[str, ...] = Field(default=(), max_length=MAX_CONTACT)
    headline: str | None = Field(default=None, max_length=160)
    skills: tuple[str, ...] = Field(default=(), max_length=MAX_SKILLS)
    experience: tuple[ResumeEntry, ...] = Field(min_length=1, max_length=MAX_ENTRIES)
    education: tuple[ResumeEntry, ...] = Field(default=(), max_length=MAX_ENTRIES)
    career_window: CareerWindow = "recent_only"

    @field_validator("name", "headline", mode="after")
    @classmethod
    def _tidy_one(cls, value: str | None) -> str | None:
        return None if value is None else (_clean(value) or None)

    @field_validator("contact", "skills", mode="after")
    @classmethod
    def _tidy_many(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(c for v in values if (c := _clean(v)))
        if any(len(c) > 120 for c in cleaned):
            raise ValueError("a contact line or a skill is at most 120 characters")
        return tuple(dict.fromkeys(cleaned))  # a skill listed twice is printed once

    @model_validator(mode="after")
    def _has_name_and_content(self) -> "ResumeContent":
        if not self.name:
            raise ValueError("a resume needs a name")
        if not any(entry.bullets for entry in self.experience):
            raise ValueError("the experience section needs at least one bullet")
        return self

    # ---- views -----------------------------------------------------------------------------------

    def bullets(self) -> tuple[ResumeBullet, ...]:
        """Every bullet of the experience section, in print order (the education has none that are
        claims: it states a school and a degree, which the experience database holds as items)."""
        return tuple(b for entry in self.experience for b in entry.bullets)

    def to_draft(self) -> ResumeDraft:
        """The view the validators check: flat bullets, skills, headline and the role headings."""
        return ResumeDraft(
            bullets=tuple(
                Bullet(text=b.text, source_item_ids=b.source_item_ids) for b in self.bullets()
            ),
            skills=self.skills,
            headline=self.headline,
            roles=tuple(
                RoleHeading(title=e.title, organisation=e.organisation, period=e.period)
                for e in self.experience
            ),
        )

    def source_item_ids(self) -> tuple[str, ...]:
        """Every experience item the resume cites, once, in first-use order."""
        seen: dict[str, None] = {}
        for entry in (*self.experience, *self.education):
            for bullet in entry.bullets:
                seen.update(dict.fromkeys(bullet.source_item_ids))
        return tuple(seen)

    def printed_text(self) -> str:
        """All the text a reader sees, in print order, one piece per line. The PDF and the DOCX must
        both contain exactly these pieces (the tests compare them against it)."""
        pieces: list[str] = [self.name, *self.contact]
        if self.headline:
            pieces.append(self.headline)
        if self.skills:
            pieces.append(", ".join(self.skills))
        for entry in (*self.experience, *self.education):
            pieces.extend(p for p in (entry.title, entry.organisation, entry.period) if p)
            pieces.extend(b.text for b in entry.bullets)
        return "\n".join(pieces)

    def content_hash(self) -> str:
        """A stable fingerprint of what the resume says (the snapshot records it)."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode()).hexdigest()
