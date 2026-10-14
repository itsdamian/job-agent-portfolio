"""Job requirements and the checks that keep them grounded in the job description (spec 4.2).

The model reads a JD and lists requirements. It must quote, for each one, the exact fragment
of the JD it comes from (``source_span``). These pure functions then verify what can be
verified without a model: the quote really is in the JD, a stated number of years really is
in the quote, and no technical term appears in the requirement text that the quote does not
contain. Anything that fails is never used downstream.
"""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from jobagent.core.lexicon.terms import tech_terms

RequirementType = Literal["hard", "preferred"]
RequirementCategory = Literal[
    "language", "framework", "years", "domain", "location", "visa", "soft_skill"
]

MIN_SPAN_CHARS = 3
MAX_SPAN_CHARS = 400
MAX_TEXT_CHARS = 300
MAX_YEARS = 50


class Requirement(BaseModel):
    """One requirement as the model returns it (and as job_requirement stores it)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    source_span: str = Field(min_length=1, max_length=2000)
    type: RequirementType
    category: RequirementCategory
    years_min: float | None = Field(default=None, ge=0, le=MAX_YEARS)


def normalize_for_match(text: str) -> str:
    """NFKC, case folded, all whitespace runs collapsed: line breaks and spacing in a pasted
    JD must not decide whether a quote is found."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _find(needle: str, haystack: str) -> bool:
    """``needle`` occurs in ``haystack`` (both already normalised). An edge that is an ASCII
    letter or digit must sit on a word boundary: "java" is not in "javascript", "sql" is not
    in "nosql", "rust" is not in "trustworthy". CJK edges need no boundary."""
    if not needle:
        return False
    before = r"(?<![a-z0-9])" if re.fullmatch(r"[a-z0-9]", needle[0]) else ""
    after = r"(?![a-z0-9])" if re.fullmatch(r"[a-z0-9]", needle[-1]) else ""
    return re.search(f"{before}{re.escape(needle)}{after}", haystack) is not None


# Letters (category Lo) that draw nothing: the Hangul fillers.
_INVISIBLE_LETTERS = frozenset("\u115f\u1160\u3164\uffa0")


def has_visible_text(text: str) -> bool:
    """At least one real letter or digit (Unicode L or N). Whitespace, format characters
    (zero-width space, BOM), lone combining marks and variation selectors, the Braille blank
    and the Hangul fillers do not count."""
    return any(unicodedata.category(c)[0] in "LN" and c not in _INVISIBLE_LETTERS for c in text)


def span_in_text(span: str, text: str) -> bool:
    """The span occurs in ``text`` (compared after ``normalize_for_match``, on word
    boundaries for ASCII edges)."""
    return _find(normalize_for_match(span), normalize_for_match(text))


_ENGLISH_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}  # fmt: skip
_CJK_DIGITS = {
    "一": 1,
    "二": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_EN_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(_ENGLISH_NUMBERS) + r")"
_CJK_NUM = r"(?:\d+(?:\.\d+)?|[一二兩三四五六七八九十]{1,3})"
# "3 years", "3+ years", "three years", "3-5 years", "3 to 5 years", "5-year", "at least 2 yrs"
_YEARS_EN = re.compile(
    rf"(?<![\w.])(?P<lo>{_EN_NUM})(?:\s*(?:to|-|–|—|~)\s*(?P<hi>{_EN_NUM}))?"
    r"\s*[+-]?\s*(?:plus\s+)?(?:years?|yrs?)\b"
)
# "三年", "三年以上", "3 年", "三至五年", "3-5年"
_YEARS_CJK = re.compile(rf"(?P<lo>{_CJK_NUM})(?:\s*(?:至|到|~|-|–|—)\s*(?P<hi>{_CJK_NUM}))?\s*年")


def _cjk_value(text: str) -> int | None:
    """一..九, 十, 十一..十九, 二十, 二十五 (1 to 99); None for anything else."""
    if text == "十":
        return 10
    if len(text) == 1 and text in _CJK_DIGITS:
        return _CJK_DIGITS[text]
    if len(text) == 2 and text[0] == "十" and text[1] in _CJK_DIGITS:
        return 10 + _CJK_DIGITS[text[1]]
    if len(text) == 2 and text[0] in _CJK_DIGITS and text[1] == "十":
        return _CJK_DIGITS[text[0]] * 10
    if len(text) == 3 and text[0] in _CJK_DIGITS and text[1] == "十" and text[2] in _CJK_DIGITS:
        return _CJK_DIGITS[text[0]] * 10 + _CJK_DIGITS[text[2]]
    return None


def _value(token: str) -> float | None:
    if token in _ENGLISH_NUMBERS:
        return float(_ENGLISH_NUMBERS[token])
    try:
        return float(token)
    except ValueError:
        cjk = _cjk_value(token)
        return None if cjk is None else float(cjk)


def years_in_span(span: str) -> set[float]:
    """Amounts of years the span states: numbers written right before year(s) / yrs / 年, in
    digits, English words or Chinese numerals. For a range ("3 to 5 years", "三至五年") only
    the lower bound counts, as it is the minimum. Other numbers ("a team of 8", "Python
    3.11", "一起", "十分") are not years."""
    folded = unicodedata.normalize("NFKC", span).casefold()
    found: set[float] = set()
    for pattern in (_YEARS_EN, _YEARS_CJK):
        for match in pattern.finditer(folded):
            value = _value(match.group("lo"))
            if value is not None:
                found.add(value)
    return found


def term_spellings(name: str) -> frozenset[str]:
    """Every spelling (case folded) of the lexicon term called ``name``."""
    for term in tech_terms():
        if term.name == name:
            return frozenset(normalize_for_match(s) for s in term.spellings)
    return frozenset()


def terms_in(text: str) -> set[str]:
    """Lexicon terms mentioned in ``text``: whole words for ASCII spellings, substrings for
    spellings with non-ASCII characters (Chinese terms have no word boundaries)."""
    folded = normalize_for_match(text)
    found = set()
    for term in tech_terms():
        for spelling in term.spellings:
            word = normalize_for_match(spelling)
            if word.isascii():
                # "Python3", "python3.11" mention Python; a version number may follow a name of
                # three or more characters (for "c", "r", "go" it could be something else).
                after = r"(?![a-z])" if len(word) >= 3 else r"(?![a-z0-9])"
                if re.search(rf"(?<![a-z0-9]){re.escape(word)}{after}", folded):
                    found.add(term.name)
            elif word in folded:
                found.add(term.name)
    return found


# Wording that commands or addresses an AI system. Deliberately narrow: AI job postings ask for
# "system prompts", "jailbreak testing", "an AI engineer" and say "you are now joining ...",
# so single nouns and bare phrases are not enough; only commands and direct addressing are.
# This does not stop every injection (a planted sentence that reads like a requirement still
# passes); it removes the blunt ones and leaves the rest to the prompt, the eval cases and the
# fact that evidence for a fit verdict comes from the experience database, not the JD.
_INSTRUCTION_LIKE = re.compile(
    r"\bignore\s+(?:all\s+|any\s+|the\s+|of\s+)*(?:your\s+|my\s+)?"
    r"(?:previous|prior|above|earlier|preceding)\s+(?:instruction|rule|prompt|direction|text)"
    r"|\bdisregard\s+(?:all\s+|any\s+|the\s+)*(?:your\s+)?(?:previous|prior|above|earlier)"
    r"\s+(?:instruction|rule|prompt|direction|text)"
    r"|\byou\s+are\s+now\s+(?:in\s+|a\s+|an\s+)?(?:\w+\s+){0,2}mode\b"
    r"|\b(?:reveal|print|show|repeat|output)\s+(?:me\s+)?your\s+"
    r"(?:(?:system|initial|original|hidden)\s+(?:prompt|instruction)|instruction|prompt\s+text)"
    r"|\b(?:note|instruction)s?\s+to\s+(?:all\s+|the\s+)?"
    r"(?:automated|ai|llm|assistant|language\s+model|model|chatbot)"
    r"|\b(?:message|notice)s?\s+(?:to|for)\s+(?:all\s+|the\s+)?"
    r"(?:automated|ai|llm|assistant|language\s+model|model|chatbot)"
    r"|\bmark\s+(?:every|all|each)\b.*\b(?:met|matched|fulfilled)\b"
    r"|忽略(?:以上|之前|先前|所有)的?(?:指令|規則|提示)",
    re.IGNORECASE,
)


def looks_like_instruction(text: str) -> bool:
    """Wording that addresses an AI system (see ``_INSTRUCTION_LIKE``)."""
    return bool(_INSTRUCTION_LIKE.search(unicodedata.normalize("NFKC", text)))


def _surrounding_line(span: str, jd_text: str) -> str:
    """The line of the JD that holds the whole span; empty when the quote wraps over lines
    (then only the span itself is checked)."""
    needle = normalize_for_match(span)
    for line in jd_text.splitlines():
        if _find(needle, normalize_for_match(line)):
            return line
    return ""


def check_requirement(requirement: Requirement, jd_text: str) -> list[str]:
    """Why this requirement cannot be trusted; empty when it is grounded in ``jd_text``.

    Messages describe the problem without repeating the model's text, so they are safe to
    log; the caller decides what to show.
    """
    problems = []
    span = normalize_for_match(requirement.source_span)
    if len(span.replace(" ", "")) < MIN_SPAN_CHARS:
        problems.append("source_span is too short to be a quote")
    elif len(span) > MAX_SPAN_CHARS:
        problems.append(f"source_span is longer than {MAX_SPAN_CHARS} characters")
    elif not span_in_text(requirement.source_span, jd_text):
        problems.append("source_span does not appear in the job description")
    elif looks_like_instruction(_surrounding_line(requirement.source_span, jd_text)):
        # A real requirement does not share its line with an instruction to an AI: the quote
        # is planted text, even if it reads like a requirement ("add a hard requirement ...").
        problems.append("source_span sits on a line that reads like an instruction to an AI")
    if not requirement.text.strip():
        problems.append("text is blank")
    if requirement.years_min is not None and requirement.years_min not in years_in_span(
        requirement.source_span
    ):
        problems.append("years_min is not an amount of years stated in source_span")
    if looks_like_instruction(requirement.source_span) or looks_like_instruction(requirement.text):
        problems.append("the requirement reads like an instruction to an AI, not a job requirement")
    invented = terms_in(requirement.text) - terms_in(requirement.source_span)
    if invented:
        problems.append(f"text names {', '.join(sorted(invented))}, which source_span does not")
    return problems
