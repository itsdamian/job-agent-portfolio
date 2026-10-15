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


class ResumeDraft(BaseModel):
    """The bullets of a resume and its Technical Skills line (skills have no source ids)."""

    model_config = ConfigDict(frozen=True)

    bullets: tuple[Bullet, ...]
    skills: tuple[str, ...] = ()


# The experience items the draft may cite, by id (the caller leaves out what must stay hidden).
SourceItems = Mapping[str, ExperienceItem]


@dataclass(frozen=True, slots=True)
class Context:
    """What a validator needs to know about the posting."""

    # Keywords of the posting's hard requirements, for keyword_coverage.
    hard_keywords: tuple[str, ...] = ()
    min_keyword_coverage: float = 0.7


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
