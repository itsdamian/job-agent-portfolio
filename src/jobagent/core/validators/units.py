"""What a number in a resume bullet measures (plan D8, Task 37b).

A bullet may not turn "30 ms" into "30%", "a team of 3" into "3 years" or "30k users" into
"saved $30k": a number is grounded only when the cited item has the same value *for the same kind
of thing*, read from the words around the number in English and Chinese:

- ``percent``, ``multiple`` (3x, 3倍, tripled), ``people``, ``money`` ($, NT$, USD, 元 ...),
  ``years`` (years, 年: only that), a plain ``count``;
- ``time``: ms, seconds, minutes, hours, days, weeks, months. The same unit must give the same
  number ("10 days" is not "14 days"); another unit is converted first and may differ by 2%
  ("24 hours" is "1 day", "30 ms" is neither "30 s" nor "30 minutes"). 12 months are 1 year;
- a rate keeps its denominator and is compared per second: "5,000/s" is "300,000 per minute";
- money keeps its currency: NT$ / TWD / 元, US$ / USD / 美金, S$ / SGD ... are different; a bare
  "$" is the same as USD and nothing else.

Magnitudes (k, M, B, thousand, million, billion, 萬, 億) always scale the number, in the bullet and
in the source alike: "10M" is 10,000,000, never 10.

A number from an item's ``metrics`` takes the kind of the same value in the item's text, or else a
hint from the metric's name; a metric with neither matches any kind (authored data is trusted to
be loosely named).
"""

import re
from dataclasses import dataclass
from typing import Literal

UnitClass = Literal["percent", "time", "multiple", "years", "people", "money", "count"]

UNIT_TOLERANCE = 0.02  # durations in different units are the same within 2%


@dataclass(frozen=True, slots=True)
class Measure:
    """What one number counts."""

    unit: UnitClass
    seconds: float | None = None  # time: seconds in one unit (ms 0.001, day 86400 ...)
    per: float | None = None  # a rate: seconds in its denominator ("per minute" 60)
    currency: str | None = None  # money: TWD, USD, SGD ... or "$" (a bare dollar sign)


_SECONDS_OF = {
    "ms": 0.001, "msec": 0.001, "msecs": 0.001, "millisecond": 0.001, "milliseconds": 0.001,
    "毫秒": 0.001, "s": 1.0, "sec": 1.0, "secs": 1.0, "second": 1.0, "seconds": 1.0, "秒": 1.0,
    "min": 60.0, "mins": 60.0, "minute": 60.0, "minutes": 60.0, "分鐘": 60.0, "分钟": 60.0,
    "h": 3600.0, "hr": 3600.0, "hrs": 3600.0, "hour": 3600.0, "hours": 3600.0, "小時": 3600.0,
    "小时": 3600.0, "day": 86_400.0, "days": 86_400.0, "天": 86_400.0, "日": 86_400.0,
    "week": 604_800.0, "weeks": 604_800.0, "週": 604_800.0, "周": 604_800.0,
    "month": 2_592_000.0, "months": 2_592_000.0, "個月": 2_592_000.0, "个月": 2_592_000.0,
}  # fmt: skip
_TIME_AFTER = re.compile(
    r"\s*[-\s]?(?P<unit>ms\b|msecs?\b|milliseconds?\b|secs?\b|seconds?\b|s\b|mins?\b|minutes?\b|"
    r"h\b|hrs?\b|hours?\b|days?\b|weeks?\b|months?\b|毫秒|秒|分鐘|分钟|小時|小时|天|週|周|個月|个月)",
    re.I,
)
_PEOPLE = (
    r"engineers?|developers?|programmers?|designers?|analysts?|managers?|people|persons?|members?|"
    r"staff|employees?|colleagues?|teammates?|interns?|reports|researchers?|scientists?|"
    r"contributors?|reviewers?|testers?|folks|headcount"
)
# Currency words and signs, most specific first; the code is what two amounts must share.
_CURRENCIES: tuple[tuple[str, str], ...] = (
    (r"nt\s?\$|ntd|twd|新台幣|新台币|台幣|台币|元|塊|块|圓", "TWD"),
    (r"us\s?\$|usd|美金|美元", "USD"),
    (r"s\s?\$|sgd", "SGD"),
    (r"a\s?\$|aud", "AUD"),
    (r"hk\s?\$|hkd", "HKD"),
    (r"€|eur", "EUR"),
    (r"£|gbp", "GBP"),
    (r"jpy|日圓|日元", "JPY"),
    (r"rmb|cny|人民幣|人民币", "CNY"),
    (r"¥|￥", "¥"),
    (r"\$|dollars?|bucks", "$"),
)
_CURRENCY_ALT = "|".join(f"(?P<c{i}>{pattern})" for i, (pattern, _) in enumerate(_CURRENCIES))
_MONEY_BEFORE = re.compile(rf"(?:{_CURRENCY_ALT})\s*$", re.I)
_MONEY_AFTER = re.compile(rf"\s*(?:{_CURRENCY_ALT}|萬元|万元)", re.I)
_CJK_ROLE = "工程師|成員|開發者|開發人員|同事|員工|設計師|分析師|主管|經理|實習生|夥伴|組員"
_AFTER: tuple[tuple[UnitClass, re.Pattern[str]], ...] = (
    (
        "percent",
        re.compile(r"\s*(?:%|percent\b|per\s?cent\b|pct\b|percentage\s+points?|個百分點)", re.I),
    ),
    ("multiple", re.compile(r"\s*(?:x\b|×|times\b|倍|-fold\b|fold\b)", re.I)),
    ("years", re.compile(r"\s*[-\s]?(?:years?\b|yrs?\b|年)", re.I)),
    (
        "people",
        re.compile(
            rf"\s*[-\s]?(?:{_PEOPLE})\b|\s*[-\s]?(?:人(?!員工)|[位名](?:{_CJK_ROLE}))", re.I
        ),
    ),
)
_TEAM_OF = re.compile(
    r"(?:team|squad|group|staff|crew|department|org(?:anisation|anization)?) of\s*$", re.I
)
_GLUED: dict[str, Measure] = {
    "%": Measure("percent"),
    "x": Measure("multiple"),
    "ms": Measure("time", 0.001),
    "s": Measure("time", 1.0),
    "sec": Measure("time", 1.0),
    "secs": Measure("time", 1.0),
    "min": Measure("time", 60.0),
    "mins": Measure("time", 60.0),
    "h": Measure("time", 3600.0),
    "hr": Measure("time", 3600.0),
    "hrs": Measure("time", 3600.0),
}
_SECONDS = {
    "second": 1.0, "sec": 1.0, "s": 1.0, "minute": 60.0, "min": 60.0, "hour": 3600.0,
    "hr": 3600.0, "h": 3600.0, "day": 86_400.0, "week": 604_800.0, "month": 2_592_000.0,
    "year": 31_536_000.0, "yr": 31_536_000.0, "秒": 1.0, "分鐘": 60.0, "分钟": 60.0,
    "小時": 3600.0, "小时": 3600.0, "天": 86_400.0, "日": 86_400.0, "週": 604_800.0,
    "周": 604_800.0, "月": 2_592_000.0, "年": 31_536_000.0,
}  # fmt: skip
# "per second", "a second", "/s", "each day", "every week" after the number; "每秒" before or after.
_RATE_AFTER = re.compile(
    r"[^.;!?\n]{0,40}?(?:\bper|\ba|\beach|\bevery|/)\s*(?:the\s+)?"
    r"(?P<unit>second|sec|s|minute|min|hour|hr|h|day|week|month|year|yr)s?\b",
    re.I,
)
_RATE_CJK = re.compile(r"每\s*(?P<unit>秒|分鐘|分钟|小時|小时|天|日|週|周|月|年)")
_MAGNITUDE_WORDS = re.compile(
    r"\s*(?P<word>trillion|billion|million|thousand|mn|bn|k|m|b|萬|万|億|亿|千)(?![A-Za-z])", re.I
)
_MAGNITUDE = {
    "thousand": 1e3, "千": 1e3, "k": 1e3, "million": 1e6, "mn": 1e6, "m": 1e6, "billion": 1e9,
    "bn": 1e9, "b": 1e9, "trillion": 1e12, "萬": 1e4, "万": 1e4, "億": 1e8, "亿": 1e8,
}  # fmt: skip
SCALE_GLUED = frozenset({"k", "m", "b", "萬", "万", "億", "亿"})


def seconds_of(unit: str) -> float:
    """Seconds in one ``unit`` (ms, seconds, minutes, hours, days, weeks, months; 秒, 分鐘 ...)."""
    return _SECONDS_OF[unit.lower()]


def _code(match: re.Match[str] | None) -> str | None:
    if match is None:
        return None
    for index, (_, code) in enumerate(_CURRENCIES):
        if match.group(f"c{index}"):
            return code
    return "TWD"  # 萬元


def money_after(text: str, end: int) -> str | None:
    """The currency code of a currency word right after the number ("30 dollars", "三萬元"), or
    None."""
    return _code(_MONEY_AFTER.match(text, end))


def compatible_currencies(a: str | None, b: str | None) -> bool:
    """Same currency; a bare "$" and "USD" are the same, but never NT$ or S$."""
    if a == b:
        return True
    return {a, b} == {"$", "USD"}


def magnitude_after(text: str, end: int, glued: str) -> tuple[float, int]:
    """(factor, end) when a magnitude follows the number: glued (10k, 3萬) or as a word right
    after it (10 million, 10 M). 1.0 and the same end when there is none. A capital K/M/B or a
    spelled-out word counts after a space; a lower-case letter does not ("10 m" is not one)."""
    if glued in SCALE_GLUED:
        return _MAGNITUDE[glued], end
    match = _MAGNITUDE_WORDS.match(text, end)
    if match is None:
        return 1.0, end
    word = match.group("word")
    if len(word) == 1 and word.isascii() and not word.isupper():
        return 1.0, end
    return _MAGNITUDE[word.lower() if word.isascii() else word], match.end()


def rate_denominator(text: str, start: int, end: int) -> float | None:
    """Seconds in the denominator of a rate stated next to the number, else None."""
    after = _RATE_AFTER.match(text, end)
    if after:
        return _SECONDS[after.group("unit").lower()]
    cjk = _RATE_CJK.search(text, max(0, start - 6), min(len(text), end + 12))
    if cjk:
        return _SECONDS[cjk.group("unit")]
    return None


def classify(text: str, start: int, end: int, glued: str) -> Measure:
    """What the number between ``start`` and ``end`` counts: the unit glued to it, or the words
    around it. ``end`` is after any magnitude word."""
    known = _GLUED.get(glued)
    if known is not None:
        return Measure(known.unit, known.seconds, rate_denominator(text, start, end))
    before = text[max(0, start - 8) : start]
    currency = _code(_MONEY_BEFORE.search(before)) or money_after(text, end)
    if currency:
        return Measure("money", None, rate_denominator(text, start, end), currency)
    if _TEAM_OF.search(text[max(0, start - 24) : start]):
        return Measure("people")
    after = text[end : end + 30]
    time = _TIME_AFTER.match(after)
    if time:
        return Measure("time", seconds_of(time.group("unit")))
    for unit_class, pattern in _AFTER:
        if pattern.match(after):
            return Measure(unit_class)
    return Measure("count", None, rate_denominator(text, start, end))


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
    rf"(?P<years>years?\b|yrs?\b)|(?P<time>seconds?\b|minutes?\b|hours?\b|days?\b|weeks?\b|"
    rf"months?\b|milliseconds?\b)|(?P<people>{_PEOPLE})\b)",
    re.I,
)


def word_value(word: str) -> int:
    parts = re.split(r"[-\s]", word.casefold())
    return sum(_NUMBER_WORDS[p] for p in parts)


def word_quantities(text: str) -> list[tuple[str, list[float], Measure]]:
    """Quantities written as English words: "twelve engineers", "three years", "twenty percent",
    "team of five", and the multiples doubled / tripled / quadrupled / halved / twice."""
    found: list[tuple[str, list[float], Measure]] = []
    for match in _WORD_QUANTITY.finditer(text):
        word = match.group("word")
        value = float(word_value(word))
        before = text[max(0, match.start() - 24) : match.start()]
        after = _WORD_AFTER.match(text, match.end())
        if after is not None:
            kind = next(name for name, hit in after.groupdict().items() if hit)
            if kind == "time":
                seconds = seconds_of(after.group("time").lower())
                found.append((word, [value], Measure("time", seconds)))
            else:
                found.append((word, [value], Measure(kind)))  # type: ignore[arg-type]
        elif _TEAM_OF.search(before):
            found.append((word, [value], Measure("people")))
    for match in _MULTIPLE_WORD.finditer(text):
        factor = float(_MULTIPLIED[match.group(1).casefold()])
        found.append((match.group(1), [factor], Measure("multiple")))
    return found


_KEY_WORDS: tuple[tuple[UnitClass, frozenset[str]], ...] = (
    ("percent", frozenset("pct percent percentage rate ratio share".split())),
    ("multiple", frozenset("x multiplier multiple factor speedup times fold".split())),
    (
        "money",
        frozenset("usd twd ntd sgd cost costs saving savings revenue budget price salary".split()),
    ),
    (
        "time",
        frozenset(
            "ms s sec secs second seconds min mins minute minutes hour hours hr hrs day days "
            "week weeks month months latency duration runtime uptime downtime elapsed ttl".split()
        ),
    ),
    ("years", frozenset("year years yr yrs tenure experience".split())),
    (
        "people",
        frozenset(
            "team people person persons engineer engineers developer developers headcount "
            "member members staff employee employees reports mentee mentees".split()
        ),
    ),
)
_KEY_SECONDS = {
    "ms": 0.001, "s": 1.0, "sec": 1.0, "secs": 1.0, "second": 1.0, "seconds": 1.0, "min": 60.0,
    "mins": 60.0, "minute": 60.0, "minutes": 60.0, "h": 3600.0, "hr": 3600.0, "hrs": 3600.0,
    "hour": 3600.0, "hours": 3600.0, "day": 86_400.0, "days": 86_400.0, "week": 604_800.0,
    "weeks": 604_800.0, "month": 2_592_000.0, "months": 2_592_000.0,
}  # fmt: skip


def key_measure(key: str) -> Measure | None:
    """The kind of thing a metric called ``key`` measures, if its name says (and the time unit,
    if the name has one: latency_ms). Words after "per" are the denominator of a rate
    ("events_per_second" counts events) and say nothing about the numerator."""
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
            seconds = None
            if unit_class == "time":
                seconds = next((_KEY_SECONDS[w] for w in words if w in _KEY_SECONDS), None)
            return Measure(unit_class, seconds)
    return None


def key_hint(key: str) -> UnitClass | None:
    """The kind of thing a metric called ``key`` measures, if its name says."""
    measure = key_measure(key)
    return measure.unit if measure else None


def same_measure(bullet: Measure, known: Measure, *, loose: bool) -> bool:
    """Do the two numbers count the same kind of thing (kind, currency, whether a rate)? A
    bullet that states a rate must match a source that states one; one that leaves it out is not
    blamed. The values are compared by the caller. ``loose``: ``known`` comes from a metric, whose
    currency, time unit and rate are not written down."""
    if bullet.unit != known.unit:
        return False
    if loose:
        return True
    if bullet.unit == "money" and not compatible_currencies(bullet.currency, known.currency):
        return False
    return bullet.per is None or known.per is not None
