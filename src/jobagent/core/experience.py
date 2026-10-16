"""Experience items: the single source of truth (spec section 3, plan D4, R7).

Pure functions only: the YAML files are read elsewhere and handed in as plain data.
``ExperienceItem`` holds the hard constraints; ``lint_documents`` adds the authoring rules
(ID format, text length, numbers in metrics, unique IDs) and reports every problem at once.
"""

import math
import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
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
    # Roles only (roles that must not add to the years of experience, e.g. an internship the
    # person does not want counted); the item can still be found and cited as evidence.
    counts_toward_tenure: StrictBool = True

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
        if "counts_toward_tenure" in self.model_fields_set and self.kind != "role":
            problems.append("counts_toward_tenure can only be set on a role")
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

# A number not glued to a preceding ASCII letter/digit or to a "letter/" prefix (so p95,
# OAuth2, K8s, HTTP/2 are not numbers), optionally a fraction (3/4), with an optional unit
# right after it (300ms, 30%, 3x, 10k, 3萬).
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(?<![A-Za-z]/)"
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?"
    r"(?:/(?P<den>\d+)(?!\d|\.\d))?"
    r"(?P<unit>%|[A-Za-z]+|\s?[萬万億亿])?"
)
_SCALE = {"k": 1e3, "m": 1e6, "b": 1e9, "萬": 1e4, "万": 1e4, "億": 1e8, "亿": 1e8}
_ORDINALS = {"st", "nd", "rd", "th"}
# Fixed phrases whose digits are not quantities.
_IDIOMS = {"24/7"}
# Words that introduce a year: "since 2019", "in 2021", "from 2019". Common prepositions
# such as "to", "of" and "by" are left out: "reduced to 2000", "3/4 of 2000 calls".
_YEAR_WORDS = {"in", "since", "from", "until", "till", "through", "during", "before", "after"}
# A range of two years: "2019 to 2022", "2019-2022", "2019 至 2022", "between 2019 and 2022".
_YEAR = r"(?:19[5-9]\d|20\d\d)"
_YEAR_RANGE = re.compile(
    rf"(?<!\d)(?P<lo>{_YEAR})\s*(?:to|-|–|~|至|到)\s*(?P<hi>{_YEAR})(?!\d)"
    rf"|\bbetween\s+(?P<blo>{_YEAR})\s+and\s+(?P<bhi>{_YEAR})(?!\d)",
    re.IGNORECASE,
)
# The longest span of years that still reads as a career span rather than two counts.
MAX_YEAR_SPAN = 50
# What a count looks like when a range is followed by one: "handled 2000-2048 requests",
# "grew from 2000 to 2048 users", "2000-2048 筆". A range followed by anything else ("2019-2022
# Python developer", "2019-2022 on payments") is years.
_COUNT_NOUNS = frozenset(
    "requests request users user items item records record rows row events event messages "
    "message orders order customers customer clients client jobs job tasks task transactions "
    "transaction calls call queries query sessions session visits visit views view downloads "
    "download files file documents document pages page tickets ticket bugs bug servers server "
    "nodes node devices device engineers people employees members member developers accounts "
    "account listings listing lines line tests test builds build deployments deployment "
    "products product projects teams team hits hit samples sample images image videos video "
    "emails email sites site stores store merchants merchant shipments shipment parcels parcel "
    "packets packet entries entry topics topic partitions partition shards shard pods pod "
    "containers container instances instance".split()
)
_COUNT_CJK = re.compile(
    r"\s*(?:筆|人|件|位|個|次|項|台|名|條|則|封|用戶|用户|使用者|客戶|訂單|請求|筆數)"
)
_NEXT_WORD = re.compile(r"\s*([A-Za-z]+)")
_PREVIOUS_WORD = re.compile(r"([A-Za-z][A-Za-z0-9.+#-]*)\s+$")


def _previous_word(text: str, start: int) -> str:
    match = _PREVIOUS_WORD.search(text[max(0, start - 40) : start])
    return match.group(1).lower() if match else ""


_OPEN_PAREN = ("(", "（")
_CLOSE_PAREN = (")", "）")


def _year_like_integer(match: re.Match[str]) -> bool:
    raw = match.group("num")
    if match.group("frac") or match.group("unit") or match.group("den") or len(raw) != 4:
        return False
    return 1950 <= int(raw) <= 2099


def _count_follows(text: str, end: int) -> bool:
    """A noun that counts things comes right after ``end``."""
    word = _NEXT_WORD.match(text, end)
    if word and word.group(1).lower() in _COUNT_NOUNS:
        return True
    return _COUNT_CJK.match(text, end) is not None


def _range_around(text: str, match: re.Match[str]) -> tuple[re.Match[str], int, int] | None:
    for span in _YEAR_RANGE.finditer(text):
        if span.start() <= match.start() < span.end():
            lo = int(span.group("lo") or span.group("blo"))
            hi = int(span.group("hi") or span.group("bhi"))
            return span, lo, hi
    return None


def _looks_like_year(text: str, match: re.Match[str], max_year: int) -> bool:
    """A 1950-2099 integer written as a year. Four forms count:

    after in / since / from / until / during ...; followed by 年; alone in parentheses,
    "(2020)"; or either end of a year range ("2019-2022", "2019 to 2022", "2019 至 2022",
    "between 2019 and 2022"). A range is years when it runs forward, ends no later than
    ``max_year`` and spans at most 50 years, unless a counting noun follows it ("handled
    2000-2048 requests", "grew from 2000 to 2048 users", "2000-2048 筆"): then both ends are
    counts. A year inside a range is judged by the range only. Anything else ("2000 users",
    "served 2000.", "reached 2000") is a count and needs metrics: a false alarm is safer than
    a missed number.
    """
    if not _year_like_integer(match):
        return False
    found = _range_around(text, match)
    if found is not None:
        span, lo, hi = found
        return (
            lo <= hi <= max_year
            and hi - lo <= MAX_YEAR_SPAN
            and not _count_follows(text, span.end())
        )
    before = text[: match.start()]
    after = text[match.end() :]
    return (
        _previous_word(text, match.start()) in _YEAR_WORDS
        or after.lstrip().startswith("年")
        or (before.rstrip().endswith(_OPEN_PAREN) and after.lstrip().startswith(_CLOSE_PAREN))
    )


@dataclass(frozen=True, slots=True)
class Scanned:
    """One quantity found in text, with where it stands (the text is NFKC-normalised)."""

    written: str
    candidates: list[float]
    start: int
    end: int
    unit: str  # the letters or sign glued to the number ("ms", "x", "%", "k"), lower case


def numbers_in_text(
    text: str, *, tags: Collection[str] = (), max_year: int | None = None
) -> list[tuple[str, list[float]]]:
    """Quantities in ``text`` as (as written, candidate values); see ``scan_numbers``."""
    return [(q.written, q.candidates) for q in scan_numbers(text, tags=tags, max_year=max_year)]


def scan_numbers(
    text: str, *, tags: Collection[str] = (), max_year: int | None = None
) -> list[Scanned]:
    """Quantities in ``text`` with their positions.

    Skipped: ordinals (1st), the 24/7 idiom, years in a year-like context, and dotted
    versions right after one of ``tags`` (``Python 3.12`` when tags include python). An
    integer after a tag is still a quantity ("Kafka 1000 topics"); write versions as v17 or
    17.x. ``10k`` / ``5M`` / ``2B`` match either the written or the scaled value; ``3/4``
    matches 0.75 or 75 (percent). The text is NFKC-normalised first (like ``search_text``), so
    full-width digits, commas and signs (``１２，０００``, ``３０％``) count as the ASCII
    quantities they look like; ``as written`` is then the normalised form.

    ``max_year`` is the latest year a year range may end in (default: next calendar year);
    tests pass it explicitly so that they do not depend on the date.
    """
    limit = date.today().year + 1 if max_year is None else max_year
    text = unicodedata.normalize("NFKC", text)
    tag_words = {t.casefold() for t in tags}
    found = []
    for match in _NUMBER.finditer(text):
        written = match.group(0)
        unit = (match.group("unit") or "").strip().lower()
        if unit in _ORDINALS or written in _IDIOMS:
            continue
        if not unit and text[match.end() : match.end() + 2].lower() == ".x":
            continue  # a version range such as 17.x
        if _looks_like_year(text, match, limit):
            continue
        is_version = bool(match.group("frac")) and not unit and not match.group("den")
        if is_version and _previous_word(text, match.start()) in tag_words:
            continue
        value = float(match.group("num").replace(",", "") + (match.group("frac") or ""))
        if match.group("den"):
            denominator = float(match.group("den"))
            if denominator == 0:
                found.append(Scanned(written, [], match.start(), match.end(), unit))
                continue
            candidates = [value / denominator, value / denominator * 100]
        else:
            candidates = [value]
            if unit in _SCALE:
                candidates.append(value * _SCALE[unit])
        found.append(Scanned(written, candidates, match.start(), match.end(), unit))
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


def numbers_missing_from_metrics(
    text: str, metrics: Mapping[str, Any], *, tags: Collection[str] = ()
) -> list[str]:
    """Numbers written in ``text`` that no value in ``metrics`` accounts for."""
    known = metric_numbers(metrics)
    return [
        written
        for written, candidates in numbers_in_text(text, tags=tags)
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


def _raw_tags(raw: Mapping[str, Any]) -> list[str]:
    tags = raw.get("tags")
    return [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []


def _after_a_tag(text: str, written: str, tags: Sequence[str]) -> bool:
    return any(
        re.search(rf"(?i)(?<![\w.]){re.escape(tag)}\s+{re.escape(written)}(?!\d|\.\d)", text)
        for tag in tags
    )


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
            tags = _raw_tags(raw)
            missing = numbers_missing_from_metrics(text, metrics, tags=tags)
            if missing:
                message = (
                    "text mentions " + ", ".join(repr(m) for m in missing) + " but metrics "
                    "has no matching value"
                )
                hints = []
                if any(m.isdigit() and len(m) == 4 and 1950 <= int(m) <= 2099 for m in missing):
                    hints.append("if it is a year, write it as 'in 2023' or '2023 年'")
                if any(
                    m.isdigit() and int(m) <= 99 and _after_a_tag(text, m, tags) for m in missing
                ):
                    hints.append("if it is a version number, write it as v17 or 17.x")
                if hints:
                    message += " (" + "; ".join(hints) + "; otherwise put it in metrics)"
                problems.append(message)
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
