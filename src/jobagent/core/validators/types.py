"""What every validator receives and returns (plan D8)."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from jobagent.core.experience import ExperienceItem

Level = Literal["block", "warn"]


class Bullet(BaseModel):
    """One resume bullet as the draft node produces it."""

    model_config = ConfigDict(frozen=True)

    text: str
    source_item_ids: tuple[str, ...] = ()


class RoleHeading(BaseModel):
    """One entry of the experience section as printed: its title line and its dates."""

    model_config = ConfigDict(frozen=True)

    title: str
    organisation: str | None = None
    period: str | None = None  # as printed: "2021 - 2023", "2024 - Present"


class ResumeDraft(BaseModel):
    """The bullets of a resume, its Technical Skills line (skills have no source ids), the headline
    under the name and the experience entries. The last two are empty when the draft has none."""

    model_config = ConfigDict(frozen=True)

    bullets: tuple[Bullet, ...]
    skills: tuple[str, ...] = ()
    headline: str | None = None
    roles: tuple[RoleHeading, ...] = ()


# The experience items the draft may cite, by id (the caller leaves out what must stay hidden).
SourceItems = Mapping[str, ExperienceItem]


@dataclass(frozen=True, slots=True)
class Context:
    """What a validator needs to know about the posting."""

    # Keywords of the posting's hard requirements, for keyword_coverage.
    hard_keywords: tuple[str, ...] = ()
    min_keyword_coverage: float = 0.7
    # The job description (None: not known, the rules that need it stay silent), and which part of
    # the career the resume shows ("recent_only" from ``recent_since`` on, or "full_history").
    jd_text: str | None = None
    career_window: Literal["recent_only", "full_history"] | None = None
    recent_since: int = 2024


@dataclass(frozen=True, slots=True)
class Finding:
    validator: str
    bullet_index: int | None  # None: about the resume as a whole
    level: Level
    message: str


Validator = Callable[[ResumeDraft, SourceItems, Context], list[Finding]]


def cited_items(source_ids: tuple[str, ...], items: SourceItems) -> list[ExperienceItem]:
    """The items a bullet cites that exist, each once, in citation order."""
    return [items[i] for i in dict.fromkeys(source_ids) if i in items]


def shown(value: str, limit: int = 64) -> str:
    """A model-written value quoted for a message: cut short, on one line."""
    one_line = " ".join(value.split())
    return repr(one_line if len(one_line) <= limit else one_line[:limit] + "…")
