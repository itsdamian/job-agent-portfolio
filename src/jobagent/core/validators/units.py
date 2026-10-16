"""What a number in a resume bullet measures: percent, time, multiple, years, people or a plain
count (plan D8, Task 37b).

A bullet may not turn "30 ms" into "30%" or "a team of 3" into "3 years": a number is grounded only
when the cited item has the same value *for the same kind of thing*. The kind is read from the
words around the number, in English and Chinese; a number from an item's ``metrics`` takes the
kind of the same value in the item's text, or else a hint from the metric's name; a metric with
neither matches any kind (authored data is trusted to be loosely named).
"""

import re
from typing import Literal

from jobagent.core.experience import Scanned

UnitClass = Literal["percent", "time", "multiple", "years", "people", "count"]

_PEOPLE = (
    r"engineers?|developers?|programmers?|designers?|analysts?|managers?|people|persons?|members?|"
    r"staff|employees?|colleagues?|teammates?|interns?|reports|researchers?|scientists?|"
    r"contributors?|reviewers?|testers?|folks|headcount"
)
_AFTER: tuple[tuple[UnitClass, re.Pattern[str]], ...] = (
    (
        "percent",
        re.compile(r"\s*(?:%|percent\b|per\s?cent\b|pct\b|percentage\s+points?|個百分點)", re.I),
    ),
    ("multiple", re.compile(r"\s*(?:x\b|×|times\b|倍|-fold\b|fold\b)", re.I)),
    (
        "time",
        re.compile(
            r"\s*(?:ms\b|msecs?\b|milliseconds?\b|secs?\b|seconds?\b|s\b|mins?\b|minutes?\b|"
            r"h\b|hrs?\b|hours?\b|days?\b|weeks?\b|毫秒|秒|分鐘|小時|天|週|周)",
            re.I,
        ),
    ),
    ("years", re.compile(r"\s*[-\s]?(?:years?\b|yrs?\b|months?\b|年|個月)", re.I)),
    ("people", re.compile(rf"\s*[-\s]?(?:{_PEOPLE})\b|\s*[-\s]?(?:人|位|名)", re.I)),
)
_TEAM_OF = re.compile(
    r"(?:team|squad|group|staff|crew|department|org(?:anisation|anization)?) of\s*$", re.I
)
_GLUED_UNIT: dict[str, UnitClass] = {
    "%": "percent", "x": "multiple", "ms": "time", "s": "time", "sec": "time", "secs": "time",
    "min": "time", "mins": "time", "h": "time", "hr": "time", "hrs": "time",
}  # fmt: skip


def classify(text: str, quantity: Scanned) -> UnitClass:
    """The kind of thing ``quantity`` counts, from the unit glued to it or the words after it."""
    glued = _GLUED_UNIT.get(quantity.unit)
    if glued is not None:
        return glued
    before = text[max(0, quantity.start - 24) : quantity.start]
    if _TEAM_OF.search(before):
        return "people"
    after = text[quantity.end : quantity.end + 30]
    for unit_class, pattern in _AFTER:
        if pattern.match(after):
            return unit_class
    return "count"


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90,
}  # fmt: skip
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_UNITS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_COMPOUND = rf"(?:{'|'.join(_TENS)})[-\s](?:{'|'.join(_UNITS)})"
_SINGLE = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
_WORD = rf"(?:{_COMPOUND}|{_SINGLE})"
_WORD_QUANTITY = re.compile(rf"(?<![A-Za-z])(?P<word>{_WORD})(?![A-Za-z])", re.I)
_MULTIPLIED = {"doubled": 2, "tripled": 3, "quadrupled": 4, "halved": 0.5, "twice": 2, "thrice": 3}
_MULTIPLE_WORD = re.compile(
    r"(?<![A-Za-z])(doubled|tripled|quadrupled|halved|twice|thrice)(?![A-Za-z])", re.I
)
# A number word is a quantity only with a noun that says what it counts; "one of the best" and
# "one service" are not figures.
_WORD_AFTER = re.compile(
    rf"\s*[-\s]?(?:(?P<percent>percent\b|per\s?cent\b)|(?P<multiple>times\b|-fold\b|fold\b)|"
    rf"(?P<years>years?\b|yrs?\b|months?\b)|(?P<time>seconds?\b|minutes?\b|hours?\b|days?\b|weeks?\b|"
    rf"milliseconds?\b)|(?P<people>{_PEOPLE})\b)",
    re.I,
)


def word_value(word: str) -> int:
    parts = re.split(r"[-\s]", word.casefold())
    return sum(_NUMBER_WORDS[p] for p in parts)


def word_quantities(text: str) -> list[tuple[str, list[float], UnitClass]]:
    """Quantities written as English words: "twelve engineers", "three years", "twenty percent",
    "team of five", and the multiples doubled / tripled / quadrupled / halved / twice."""
    found: list[tuple[str, list[float], UnitClass]] = []
    for match in _WORD_QUANTITY.finditer(text):
        word = match.group("word")
        value = float(word_value(word))
        before = text[max(0, match.start() - 24) : match.start()]
        after = _WORD_AFTER.match(text, match.end())
        if after is not None:
            unit_class = next(name for name, hit in after.groupdict().items() if hit)
            found.append((word, [value], unit_class))  # type: ignore[arg-type]
        elif _TEAM_OF.search(before):
            found.append((word, [value], "people"))
    for match in _MULTIPLE_WORD.finditer(text):
        found.append((match.group(1), [float(_MULTIPLIED[match.group(1).casefold()])], "multiple"))
    return found


_KEY_WORDS: tuple[tuple[UnitClass, frozenset[str]], ...] = (
    ("percent", frozenset("pct percent percentage rate ratio share".split())),
    ("multiple", frozenset("x multiplier multiple factor speedup times fold".split())),
    (
        "time",
        frozenset(
            "ms s sec secs second seconds min mins minute minutes hour hours hr hrs day days "
            "week weeks latency duration runtime uptime downtime elapsed ttl".split()
        ),
    ),
    ("years", frozenset("year years yr yrs tenure month months experience".split())),
    (
        "people",
        frozenset(
            "team people person persons engineer engineers developer developers headcount "
            "member members staff employee employees reports mentee mentees".split()
        ),
    ),
)


def key_hint(key: str) -> UnitClass | None:
    """The kind of thing a metric called ``key`` measures, if its name says. Words after "per"
    are the denominator of a rate ("events_per_second" counts events) and say nothing."""
    words: list[str] = []
    skip = False
    for word in re.split(r"[^a-z0-9]+", key.lower()):
        if skip:
            skip = False
            continue
        if word == "per":
            skip = True
            continue
        words.append(word)
    for unit_class, vocabulary in _KEY_WORDS:
        if vocabulary.intersection(words):
            return unit_class
    return None
