"""The user's own rules for the resume that code can judge (spec section 5, plan D8, Task 38).

Each rule is a validator function (``(ResumeDraft, SourceItems, Context) -> list[Finding]``) with a
stable name. The ``rule`` table lists which rules exist and are enabled, with a ``check_fn`` that
names one of ``STYLE_CHECKS``: a new rule is a function here plus a row, no prompt changes, and an
enabled row whose function is missing stops the program at start (services/rules.py).

Built in:

- ``no_em_dash``: no em dash (U+2014 and its look-alikes, a spaced ` -- `) anywhere in the text;
- ``no_tech_in_role_title``: a role's title line does not list technologies in parentheses; they
  belong in the Technical Skills section;
- ``php_not_emphasised``: when the job description does not mention PHP (or a PHP framework such
  as Laravel), PHP is not in the headline, not in the first bullet, and not what most bullets
  are about;
- ``career_window_format``: with ``recent_only`` only roles from 2024 on are listed; with
  ``full_history`` dates are printed as years only; a role without dates is reported.

(Not claiming technologies without experience is ``tech_grounded`` / ``claim_supported``; filling a
page is ``page_fit``.)
"""

import re
import unicodedata
from dataclasses import dataclass

from .tech_grounded import technologies_in
from .types import Context, Finding, ResumeDraft, SourceItems, Validator, shown

# Dashes that read as an em dash: U+2014, the horizontal bar, the double and triple oblique
# hyphens, the vertical and small em dashes, the figure dash and the full-width hyphen (the last
# two before NFKC turns them into a plain hyphen). The en dash stays allowed for ranges.
EM_DASHES = ("\u2014", "\u2015", "\u2e3a", "\u2e3b", "\ufe31", "\ufe58", "\u2012", "\uff0d")
_SPACED_DOUBLE_HYPHEN = re.compile(r"\s-{2,}\s")

_PAREN = re.compile(r"[(（\[【]([^)）\]】]*)[)）\]】]")
# PHP itself (PHP8, php7.4 count) and the frameworks that mean PHP: a posting that asks for Laravel
# asks for PHP, and a resume that leads with Laravel leads with PHP.
PHP_FRAMEWORKS = (
    "Laravel",
    "Symfony",
    "CodeIgniter",
    "WordPress",
    "Drupal",
    "Magento",
    "CakePHP",
    "Yii",
)
_PHP = re.compile(
    rf"(?<![A-Za-z0-9])(?:php(?![A-Za-z])|(?:{'|'.join(PHP_FRAMEWORKS)})(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
_PRESENT = r"(?:present|now|current|ongoing|至今|現在|现在|迄今|目前)"
# "2021", "2021 - 2023", "2024 至 Present", "2021年 - 2023年": years and nothing else.
_SEP = r"(?:-|–|~|至|到|to)"
_YEAR_ONLY = re.compile(
    rf"^\s*(?P<start>\d{{4}})\s*年?\s*"
    rf"(?:{_SEP}\s*(?P<end>\d{{4}})\s*年?|(?:{_SEP}\s*)?{_PRESENT})?\s*$",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?<!\d)(19[5-9]\d|20\d\d)(?!\d)")
_PRESENT_WORD = re.compile(_PRESENT, re.IGNORECASE)


def _texts(draft: ResumeDraft) -> list[tuple[int | None, str]]:
    """Every piece of text of the draft with its bullet index (None: not a bullet)."""
    pieces: list[tuple[int | None, str]] = [(i, b.text) for i, b in enumerate(draft.bullets)]
    pieces += [(None, s) for s in draft.skills]
    if draft.headline:
        pieces.append((None, draft.headline))
    for role in draft.roles:
        pieces += [(None, v) for v in (role.title, role.organisation, role.period) if v]
    return pieces


def no_em_dash(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, text in _texts(draft):
        folded = unicodedata.normalize("NFKC", text)
        if any(
            dash in text or dash in folded for dash in EM_DASHES
        ) or _SPACED_DOUBLE_HYPHEN.search(folded):
            findings.append(
                Finding("no_em_dash", index, "block", f"the text has an em dash: {shown(text)}")
            )
    return findings


def no_tech_in_role_title(
    draft: ResumeDraft, items: SourceItems, context: Context
) -> list[Finding]:
    findings = []
    for role in draft.roles:
        in_parentheses = {
            name for inner in _PAREN.findall(role.title) for name in technologies_in(inner)
        }
        everywhere = technologies_in(role.title)
        # a technology in parentheses, or two or more technologies whatever separates them
        # ("Engineer | Python | Go", "Engineer: Python / Go", "Engineer - Python, Go")
        if in_parentheses or len(everywhere) >= 2:
            named = sorted(everywhere)
            findings.append(
                Finding(
                    "no_tech_in_role_title",
                    None,
                    "block",
                    f"the title {shown(role.title)} lists technologies ({', '.join(named)}); "
                    "put them in the Technical Skills section",
                )
            )
    return findings


def php_not_emphasised(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    if context.jd_text is None or _PHP.search(context.jd_text):
        return []  # the posting is not known, or it asks for PHP
    findings = []
    if draft.headline and _PHP.search(draft.headline):
        findings.append(
            Finding(
                "php_not_emphasised",
                None,
                "block",
                "the headline names PHP (or a PHP framework), which the job description does not "
                "mention; lead with the whole career (backend, full-stack, software engineer, "
                "DevOps)",
            )
        )
    if draft.bullets and _PHP.search(draft.bullets[0].text):
        findings.append(
            Finding(
                "php_not_emphasised",
                0,
                "block",
                "the first bullet is about PHP (or a PHP framework), which the job description "
                "does not mention",
            )
        )
    mentioning = [i for i, b in enumerate(draft.bullets) if _PHP.search(b.text)]
    if len(mentioning) >= 2 and len(mentioning) * 3 > len(draft.bullets):
        findings.append(
            Finding(
                "php_not_emphasised",
                None,
                "warn",
                f"PHP is in {len(mentioning)} of {len(draft.bullets)} bullets, which the job "
                "description does not mention",
            )
        )
    return findings


@dataclass(frozen=True, slots=True)
class Period:
    start: int | None
    end: int | None  # None: ongoing or not stated
    ongoing: bool


def parse_period(period: str) -> Period:
    """The years of a printed period; ``ongoing`` for "Present" / 至今."""
    years = [int(y) for y in _YEAR.findall(period)]
    return Period(
        years[0] if years else None,
        years[1] if len(years) > 1 else None,
        _PRESENT_WORD.search(period) is not None,
    )


def career_window_format(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    window = context.career_window
    findings = []
    for role in draft.roles:
        label = shown(role.title)
        if not role.period:
            if window == "recent_only":
                findings.append(
                    Finding(
                        "career_window_format",
                        None,
                        "warn",
                        f"{label} has no dates, so it cannot be checked against "
                        f"{context.recent_since} to now",
                    )
                )
            continue
        if window == "full_history" and not _YEAR_ONLY.match(role.period):
            findings.append(
                Finding(
                    "career_window_format",
                    None,
                    "block",
                    f"the dates of {label} are {shown(role.period)}; the full history is printed "
                    "as years only",
                )
            )
        if window == "recent_only":
            period = parse_period(role.period)
            since = context.recent_since
            ended = (
                period.end if period.end is not None else (None if period.ongoing else period.start)
            )
            if ended is not None and ended < since:
                findings.append(
                    Finding(
                        "career_window_format",
                        None,
                        "block",
                        f"{label} ended in {ended}, before {since}; with enough recent "
                        f"experience only {since} to now is listed",
                    )
                )
            elif period.start is not None and period.start < since:
                findings.append(
                    Finding(
                        "career_window_format",
                        None,
                        "warn",
                        f"{label} shows {period.start}, before {since}; list {since} to now only",
                    )
                )
    return findings


STYLE_CHECKS: dict[str, Validator] = {
    "no_em_dash": no_em_dash,
    "no_tech_in_role_title": no_tech_in_role_title,
    "php_not_emphasised": php_not_emphasised,
    "career_window_format": career_window_format,
}


@dataclass(frozen=True, slots=True)
class RuleDefinition:
    """A rule as the ``rule`` table stores it."""

    id: str
    description: str
    check_fn: str


BUILTIN_RULES: tuple[RuleDefinition, ...] = (
    RuleDefinition("no_em_dash", "No em dash anywhere in the resume.", "no_em_dash"),
    RuleDefinition(
        "no_tech_in_role_title",
        "A role's title line does not list technologies in parentheses; they go in the "
        "Technical Skills section.",
        "no_tech_in_role_title",
    ),
    RuleDefinition(
        "php_not_emphasised",
        "When the job description does not mention PHP, PHP does not lead or dominate the resume.",
        "php_not_emphasised",
    ),
    RuleDefinition(
        "career_window_format",
        "Recent-only resumes list only 2024 onwards; full histories print dates as years only.",
        "career_window_format",
    ),
)


def run_style_rules(
    draft: ResumeDraft,
    items: SourceItems,
    context: Context,
    check_fns: list[str],
) -> list[Finding]:
    """The findings of the named checks (a rule's ``check_fn``), resume-wide ones last."""
    findings = []
    for name in check_fns:
        findings.extend(STYLE_CHECKS[name](draft, items, context))
    return sorted(findings, key=lambda f: (f.bullet_index is None, f.bullet_index or 0))
