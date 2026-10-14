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


def span_in_text(span: str, text: str) -> bool:
    """The span occurs in ``text`` (compared after ``normalize_for_match``)."""
    needle = normalize_for_match(span)
    return bool(needle) and needle in normalize_for_match(text)


_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?")
_ENGLISH_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}  # fmt: skip
_ENGLISH_WORD = re.compile(r"[a-z]+")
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
_CJK_NUMBER = re.compile(r"[一二兩三四五六七八九十]+")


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


def numbers_in_span(span: str) -> set[float]:
    """Numbers written in the span as digits, English words ("three") or Chinese numerals
    ("三年", "十二")."""
    folded = unicodedata.normalize("NFKC", span).casefold()
    found = {float(m.group(0)) for m in _NUMBER.finditer(folded)}
    found |= {
        float(_ENGLISH_NUMBERS[w]) for w in _ENGLISH_WORD.findall(folded) if w in _ENGLISH_NUMBERS
    }
    for match in _CJK_NUMBER.finditer(folded):
        value = _cjk_value(match.group(0))
        if value is not None:
            found.add(float(value))
    return found


def _terms_in(text: str) -> set[str]:
    """Lexicon terms mentioned in ``text``: whole words for ASCII spellings, substrings for
    spellings with non-ASCII characters (Chinese terms have no word boundaries)."""
    folded = normalize_for_match(text)
    found = set()
    for term in tech_terms():
        for spelling in term.spellings:
            word = normalize_for_match(spelling)
            if word.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", folded):
                    found.add(term.name)
            elif word in folded:
                found.add(term.name)
    return found


# Phrases that address an AI rather than a candidate. No real requirement is worded like this,
# so a "requirement" quoting one is the model having followed text planted in the JD. This
# does not stop every injection (a planted sentence that reads like a requirement still
# passes); it removes the blunt ones and leaves the rest to the prompt, the eval cases and
# the fact that evidence for a fit verdict comes from the experience database, not the JD.
_INSTRUCTION_LIKE = re.compile(
    r"ignore\s+(?:all\s+|any\s+|the\s+)*(?:previous|prior|above|earlier|preceding)\s+"
    r"(?:instruction|rule|prompt|direction)"
    r"|disregard\s+(?:all\s+|any\s+|the\s+)*(?:previous|prior|above|earlier)"
    r"|system\s+prompt|developer\s+mode|jailbreak|you\s+are\s+now\b"
    r"|(?:note|message|notice|instruction)s?\s+(?:to|for)\s+(?:the\s+)?(?:automated|ai|llm|assistant|model)"
    r"|(?:as|to)\s+an?\s+(?:ai|llm|language\s+model)\b"
    r"|mark\s+(?:every|all|each)\b.*\b(?:met|matched|fulfilled)"
    r"|忽略(?:以上|之前|先前|所有)的?(?:指令|規則|提示)",
    re.IGNORECASE,
)


def looks_like_instruction(text: str) -> bool:
    """Wording that addresses an AI system (see ``_INSTRUCTION_LIKE``)."""
    return bool(_INSTRUCTION_LIKE.search(unicodedata.normalize("NFKC", text)))


def _surrounding_text(span: str, jd_text: str) -> str:
    """The line of the JD that holds the span; if the quote wraps over lines, its paragraph.
    Empty when the span is not found."""
    needle = normalize_for_match(span)
    if not needle:
        return ""
    for line in jd_text.splitlines():
        if needle in normalize_for_match(line):
            return line
    for paragraph in re.split(r"\n\s*\n", jd_text):
        if needle in normalize_for_match(paragraph):
            return paragraph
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
    elif looks_like_instruction(_surrounding_text(requirement.source_span, jd_text)):
        # A real requirement does not share its line with an instruction to an AI: the quote
        # is planted text, even if it reads like a requirement ("add a hard requirement ...").
        problems.append("source_span sits in text that reads like an instruction to an AI")
    if not requirement.text.strip():
        problems.append("text is blank")
    if requirement.years_min is not None and requirement.years_min not in numbers_in_span(
        requirement.source_span
    ):
        problems.append("years_min is not a number stated in source_span")
    if looks_like_instruction(requirement.source_span) or looks_like_instruction(requirement.text):
        problems.append("the requirement reads like an instruction to an AI, not a job requirement")
    invented = _terms_in(requirement.text) - _terms_in(requirement.source_span)
    if invented:
        problems.append(f"text names {', '.join(sorted(invented))}, which source_span does not")
    return problems
