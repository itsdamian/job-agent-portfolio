"""Experience items: the single source of truth (spec section 3, plan D4, R7).

Pure functions only: the YAML files are read elsewhere and handed in as plain data.
``ExperienceItem`` holds the hard constraints; ``lint_documents`` adds the authoring rules
(ID format, text length, numbers in metrics, unique IDs) and reports every problem at once.
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    ValidationError,
    model_validator,
)

Kind = Literal["role", "achievement", "project", "skill", "education", "certification"]
Status = Literal["done", "in_progress"]
Visibility = Literal["public", "private"]

ID_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
MAX_ID_LENGTH = 64
_YEAR_MONTH = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")

# Kinds that must say where and when they happened.
ORG_REQUIRED: frozenset[str] = frozenset({"role", "achievement", "project", "education"})
START_REQUIRED: frozenset[str] = frozenset({"role", "achievement", "project", "education"})


def parse_year_month(value: object) -> date:
    """``"2024-03"`` -> ``date(2024, 3, 1)``. Full dates and other types are rejected."""
    if isinstance(value, date):
        raise ValueError("write the month as YYYY-MM, not a full date")
    if not isinstance(value, str) or not (match := _YEAR_MONTH.fullmatch(value.strip())):
        raise ValueError("must be a month written as YYYY-MM")
    return date(int(match.group(1)), int(match.group(2)), 1)


YearMonth = Annotated[date, BeforeValidator(parse_year_month)]
Number = StrictInt | StrictFloat
MetricValue = Number | list[Number]


class ExperienceItem(BaseModel):
    """One fact from the experience database; fields follow spec section 3."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # pydantic patterns search rather than match, hence the explicit anchors.
    id: str = Field(pattern=f"^{ID_PATTERN.pattern}$", max_length=MAX_ID_LENGTH)
    kind: Kind
    org: str | None = Field(default=None, min_length=1)
    period_start: YearMonth | None = None
    period_end: YearMonth | None = None
    text: str = Field(min_length=1)
    metrics: dict[str, MetricValue] = Field(default_factory=dict)
    tags: list[str] = Field(min_length=1)
    status: Status = "done"
    visibility: Visibility = "public"

    @model_validator(mode="after")
    def _consistent(self) -> "ExperienceItem":
        problems = []
        if not self.text.strip():
            problems.append("text is blank")
        if any(not tag.strip() for tag in self.tags):
            problems.append("tags must not contain blank values")
        seen: set[str] = set()
        for tag in self.tags:
            if tag.casefold() in seen:
                problems.append(f"tag {tag!r} appears more than once")
            seen.add(tag.casefold())
        if self.kind in ORG_REQUIRED and not self.org:
            problems.append(f"org is required for kind {self.kind!r}")
        if self.kind in START_REQUIRED and self.period_start is None:
            problems.append(f"period_start is required for kind {self.kind!r}")
        if self.period_end is not None and self.period_start is None:
            problems.append("period_end is set but period_start is missing")
        if self.period_start and self.period_end and self.period_end < self.period_start:
            problems.append("period_end is before period_start")
        if self.status == "in_progress" and self.period_end is not None:
            problems.append("an in_progress item must not have a period_end")
        if problems:
            raise ValueError("; ".join(problems))
        return self


# --- numbers in text ---------------------------------------------------------------------

# A number not glued to a preceding ASCII letter/digit (so p95, OAuth2, K8s, HTTP/2 are not
# numbers) with an optional unit right after it (300ms, 30%, 3x, 10k).
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_./])(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?(?P<unit>%|[A-Za-z]+)?"
)
_SCALE = {"k": 1e3, "m": 1e6, "b": 1e9}
_ORDINALS = {"st", "nd", "rd", "th"}


def numbers_in_text(text: str) -> list[tuple[str, list[float]]]:
    """Quantities in ``text`` as (as written, candidate values).

    Years (1950-2099 without a unit), ordinals and ratios (24/7) are skipped.
    ``10k`` / ``5M`` / ``2B`` match either the written or the scaled value, since metrics
    may store either.
    """
    found = []
    for match in _NUMBER.finditer(text):
        raw = match.group("num").replace(",", "")
        value = float(raw + (match.group("frac") or ""))
        unit = (match.group("unit") or "").lower()
        if unit in _ORDINALS or text[match.end() : match.end() + 1] == "/":
            continue  # 1st, 2nd ...; and ratios such as 24/7
        if not unit and not match.group("frac") and 1950 <= value <= 2099 and len(raw) == 4:
            continue
        candidates = [value]
        if unit in _SCALE:
            candidates.append(value * _SCALE[unit])
        found.append((match.group(0), candidates))
    return found


def metric_numbers(metrics: Mapping[str, Any]) -> list[float]:
    """Every number stored in a metrics mapping (scalars and list elements)."""
    values: list[float] = []
    for value in metrics.values():
        items = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, int | float) and not isinstance(item, bool):
                values.append(float(item))
    return values


def numbers_missing_from_metrics(text: str, metrics: Mapping[str, Any]) -> list[str]:
    """Numbers written in ``text`` that no value in ``metrics`` accounts for."""
    known = metric_numbers(metrics)
    return [
        written
        for written, candidates in numbers_in_text(text)
        if not any(
            math.isclose(c, k, rel_tol=1e-9, abs_tol=1e-9) for c in candidates for k in known
        )
    ]


# --- lint ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class LintIssue:
    """One problem, located by file and (when known) item."""

    file: str
    message: str
    item: str | None = None
    severity: Literal["error", "warning"] = "error"

    def __str__(self) -> str:
        where = f"{self.file}: {self.item}" if self.item else self.file
        return f"{self.severity}: {where}: {self.message}"


@dataclass(frozen=True)
class Document:
    """The parsed content of one YAML file: expected to be a list of item mappings."""

    file: str
    data: Any


def _item_label(raw: Any, index: int) -> str:
    item_id = raw.get("id") if isinstance(raw, Mapping) else None
    if isinstance(item_id, str) and item_id.strip():
        return item_id
    return f"item #{index + 1}"


def _field_errors(error: ValidationError) -> list[str]:
    messages = []
    for err in error.errors():
        field = ".".join(str(p) for p in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        if err["type"] == "missing":
            messages.append(f"{field} is required")
        elif err["type"] == "extra_forbidden":
            messages.append(f"unknown field {field!r}")
        elif err["type"] == "string_pattern_mismatch" and field == "id":
            messages.append(
                "id must be lowercase letters and digits in at least two '-'-separated "
                "parts, e.g. 'acme-search-latency'"
            )
        else:
            messages.append(f"{field}: {msg}" if field else msg)
    return messages


def lint_item(raw: Any, max_text_chars: int) -> list[str]:
    """Problems with one raw item mapping (empty when it is a valid, well-written item)."""
    if not isinstance(raw, Mapping):
        return [f"must be a mapping of fields, got {type(raw).__name__}"]
    problems: list[str] = []
    try:
        ExperienceItem.model_validate(raw)
    except ValidationError as exc:
        problems.extend(_field_errors(exc))

    # Authoring rules, checked on the raw data so they report even when typing fails.
    text = raw.get("text")
    if isinstance(text, str):
        if len(text) > max_text_chars:
            problems.append(
                f"text has {len(text)} characters (max {max_text_chars}); "
                "split it into one item per fact"
            )
        metrics = raw.get("metrics") or {}
        if isinstance(metrics, Mapping):
            missing = numbers_missing_from_metrics(text, metrics)
            if missing:
                problems.append(
                    "text mentions " + ", ".join(repr(m) for m in missing) + " but metrics "
                    "has no matching value"
                )
    return problems


def lint_documents(documents: Sequence[Document], max_text_chars: int) -> list[LintIssue]:
    """Lint every item in every document, plus ID uniqueness across documents."""
    issues: list[LintIssue] = []
    first_seen: dict[str, str] = {}
    for doc in documents:
        if doc.data is None:
            issues.append(LintIssue(doc.file, "file has no items"))
            continue
        if not isinstance(doc.data, list):
            issues.append(LintIssue(doc.file, "top level must be a list of items"))
            continue
        if not doc.data:
            issues.append(LintIssue(doc.file, "file has no items"))
        for index, raw in enumerate(doc.data):
            label = _item_label(raw, index)
            for problem in lint_item(raw, max_text_chars):
                issues.append(LintIssue(doc.file, problem, item=label))
            item_id = raw.get("id") if isinstance(raw, Mapping) else None
            if isinstance(item_id, str):
                if item_id in first_seen:
                    issues.append(
                        LintIssue(
                            doc.file, f"duplicate id, first used in {first_seen[item_id]}", label
                        )
                    )
                else:
                    first_seen[item_id] = doc.file
    return issues
