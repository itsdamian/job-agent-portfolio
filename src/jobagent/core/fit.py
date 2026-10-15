"""Fit assessment rules (spec 4.3, plan D7): everything that can be decided without a model.

The model only does what needs reading comprehension: judging whether the candidate evidence
the program retrieved supports a requirement, and phrasing the recruiter's summary. Code
decides the rest:

- evidence must be a non-empty subset of the candidates the program retrieved for that
  requirement (met or partial), and a reason may only name technologies the requirement or
  the evidence names;
- evidence that is only "in progress" can support partial at best;
- requirements stating a number of years are judged from the dates in the experience
  database, never by the model;
- location and visa requirements are not experience and are left out of the matching;
- the score, the recommendation and the career window are computed.

The thresholds below are the first version's choices; they are constants so the fit eval
(spec section 6) can tune them.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from jobagent.core.requirements import (
    Requirement,
    looks_like_instruction,
    normalize_for_match,
    term_spellings,
    terms_in,
)
from jobagent.core.years import (
    CareerWindow,
    Period,
    choose_window,
    compute_tenure,
    months_to_years,
)

Verdict = Literal["met", "partial", "gap"]
Recommendation = Literal["apply", "apply_as_practice", "skip"]
MatchSource = Literal["model", "dates", "no_candidates", "fallback"]

# Requirement categories that experience cannot answer; they are reported, not scored.
UNCHECKED_CATEGORIES = frozenset({"location", "visa"})

MAX_EVIDENCE = 6
MAX_REASON_CHARS = 400
WEIGHT = {"hard": 3, "preferred": 1}
VERDICT_VALUE = {"met": Decimal(1), "partial": Decimal("0.5"), "gap": Decimal(0)}
# A years requirement is partial when at least this share of the years is there.
PARTIAL_YEARS_SHARE = Decimal("0.5")
# Recommendation thresholds (score 0-100, share of hard requirements that are gaps).
APPLY_SCORE = 70
APPLY_WITH_HARD_GAPS_SCORE = 80
APPLY_MAX_HARD_GAP_SHARE = Decimal("0.2")
PRACTICE_SCORE = 40
SUMMARY_MIN_SENTENCES = 3
SUMMARY_MAX_SENTENCES = 5
SUMMARY_MAX_CHARS = 1200


class AssessmentError(ValueError):
    """The assessment cannot be made (e.g. no requirement can be matched)."""


@dataclass(frozen=True, slots=True)
class IdentifiedRequirement:
    id: int  # job_requirement.id
    requirement: Requirement


@dataclass(frozen=True, slots=True)
class Candidate:
    """An experience item the program retrieved as possible evidence."""

    id: str
    kind: str
    org: str | None
    text: str
    tags: tuple[str, ...]
    status: str  # done | in_progress


@dataclass(frozen=True, slots=True)
class RoleItem:
    """What tenure needs from a role: when, where, and what it was tagged with."""

    id: str
    tags: tuple[str, ...]
    period_start: date
    period_end: date | None  # None = ongoing
    org: str | None = None
    counts_toward_tenure: bool = True  # False: not part of any years of experience


class Judgement(BaseModel):
    """The model's verdict on one requirement."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    requirement_index: int = Field(ge=0)
    verdict: Verdict
    evidence_item_ids: list[str] = Field(default_factory=list, max_length=MAX_EVIDENCE)
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)


class Judgements(BaseModel):
    judgements: list[Judgement] = Field(max_length=100)


class Summary(BaseModel):
    summary: str = Field(min_length=1, max_length=SUMMARY_MAX_CHARS * 2)


@dataclass(frozen=True, slots=True)
class Match:
    """The final, checked verdict on one requirement (one requirement_match row)."""

    requirement_id: int
    verdict: Verdict
    evidence_item_ids: tuple[str, ...]
    reason: str
    source: MatchSource

    def __post_init__(self) -> None:
        if self.verdict != "gap" and not self.evidence_item_ids:
            raise ValueError("met and partial verdicts need evidence")
        if not self.reason.strip():
            raise ValueError("a match needs a reason")


# --- judging a requirement with retrieved candidates --------------------------------------------


def check_judgement(
    judgement: Judgement, requirement: Requirement, candidates: Sequence[Candidate]
) -> list[str]:
    """Why a model verdict cannot be accepted; empty when it can. Messages never repeat
    the model's text."""
    problems = []
    allowed = {c.id for c in candidates}
    cited = judgement.evidence_item_ids
    if len(set(cited)) != len(cited):
        problems.append("evidence_item_ids lists an item twice")
    outside = [i for i in cited if i not in allowed]
    if outside:
        problems.append(f"evidence_item_ids has {len(outside)} id(s) that were not offered")
    if judgement.verdict != "gap" and not cited:
        problems.append(f"verdict {judgement.verdict} needs at least one evidence item")
    if looks_like_instruction(judgement.reason):
        problems.append("reason reads like an instruction to an AI")
    known = terms_in(requirement.text) | terms_in(requirement.source_span)
    for candidate in candidates:
        if candidate.id in cited:
            known |= terms_in(f"{candidate.text} {' '.join(candidate.tags)}")
    invented = terms_in(judgement.reason) - known
    if invented:
        problems.append(
            f"reason names {', '.join(sorted(invented))}, which neither the requirement nor "
            "the cited evidence does"
        )
    return problems


def accept_judgement(
    identified: IdentifiedRequirement, judgement: Judgement, candidates: Sequence[Candidate]
) -> Match:
    """Turn a judgement that passed ``check_judgement`` into a Match, applying the rules
    the model does not get to decide."""
    verdict = judgement.verdict
    reason = judgement.reason.strip()
    if verdict == "gap":
        return Match(identified.id, "gap", (), reason, "model")
    evidence = tuple(dict.fromkeys(judgement.evidence_item_ids))
    by_id = {c.id: c for c in candidates}
    if verdict == "met" and all(by_id[i].status == "in_progress" for i in evidence):
        verdict = "partial"
        reason = f"{reason} (Evidence is in progress, not completed.)"
    return Match(identified.id, verdict, evidence, reason, "model")


def gap_match(identified: IdentifiedRequirement, reason: str, source: MatchSource) -> Match:
    return Match(identified.id, "gap", (), reason, source)


# --- years come from dates ---------------------------------------------------------------------

YearsKind = Literal["general", "technology", "qualified"]

# Words that say nothing about *what* the years were spent on.
_GENERIC_WORDS = frozenset(
    """a an the of in on with using and or for to at least minimum min more than plus over
    year years yr yrs experience experienced professional professionally relevant work working
    total overall hands-on practical proven strong solid demonstrated extensive
    such as one any either both all well including like""".split()
)
_GENERIC_CJK = (
    "年資",
    "以上",
    "工作",
    "經驗",
    "相關",
    "專業",
    "資歷",
    "至少",
    "具備",
    "擁有",
    "年",
    "或",
    "和",
    "及",
    "與",
    "、",
)
_WORD = re.compile(r"[a-z][a-z-]*")


def _strip_terms(text: str) -> str:
    """``text`` normalised, with the lexicon terms in it blanked out."""
    folded = normalize_for_match(text)
    for term in terms_in(text):
        for spelling in sorted(term_spellings(term), key=len, reverse=True):
            folded = re.sub(rf"(?<![a-z0-9]){re.escape(spelling)}(?![a-z0-9])", " ", folded)
    return folded


def _has_qualifier(text: str) -> bool:
    """Anything in ``text`` besides numbers, years wording, generic words, connectors and
    lexicon terms. Letters of any script other than plain Latin (Chinese, kana, Hangul,
    Cyrillic, accented Latin ...) count: they can only be a qualifier or a word we do not know."""
    folded = _strip_terms(text)
    for word in _GENERIC_CJK:
        folded = folded.replace(word, " ")
    folded = re.sub(r"[一二兩三四五六七八九十]", " ", folded)  # numerals in "三年以上"
    if any(c.isalpha() and not ("a" <= c <= "z") for c in folded):
        return True
    return any(word not in _GENERIC_WORDS for word in _WORD.findall(folded))


_OR_CUES = re.compile(r"\bor\b|/|或|、|\bone\s+of\b|\bsuch\s+as\b|\beither\b|\bany\s+of\b")
_AND_CUES = re.compile(r"\band\b|&|和|及|與|\bboth\b|\ball\s+of\b|\bas\s+well\s+as\b")


def technology_join(requirement: Requirement) -> Literal["and", "or"] | None:
    """How several named technologies combine: "and" (every one needs the years), "or" (any
    one of them does), or None when the wording does not say (a bare list, "and/or", an
    "and" mixed with "or"). One technology is always "and". The text and the quote are both
    read, so a paraphrase that changes the logic makes it ambiguous."""
    if len(terms_in(requirement.text)) <= 1:
        return "and"
    words = f"{_strip_terms(requirement.text)} {_strip_terms(requirement.source_span)}"
    either, both = bool(_OR_CUES.search(words)), bool(_AND_CUES.search(words))
    if either and not both:
        return "or"
    if both and not either:
        return "and"
    return None


def classify_years(requirement: Requirement) -> YearsKind:
    """How a requirement with ``years_min`` is judged.

    general: only a number of years of work ("5+ years of experience"): all roles count.
    technology: years of named technologies and nothing else ("3+ years Python or Go"): dates
    decide, combining the technologies as the wording says (``technology_join``).
    qualified: years of something dates cannot tell (an industry, leading teams, "backend"),
    a qualifier in a script we cannot read, or technologies combined in an unclear way: the
    model judges it from evidence and code then checks the cited roles' dates.
    Both the short text and the quoted span must be free of qualifiers.
    """
    if _has_qualifier(requirement.text) or _has_qualifier(requirement.source_span):
        return "qualified"
    if not terms_in(requirement.text):
        return "general"
    return "technology" if technology_join(requirement) is not None else "qualified"


def _counting(roles: Sequence[RoleItem]) -> list[RoleItem]:
    """The roles that add to years of experience."""
    return [r for r in roles if r.counts_toward_tenure]


def _role_months(roles: Sequence[RoleItem], as_of: date) -> int:
    return compute_tenure(
        [Period(r.period_start, r.period_end) for r in _counting(roles)], as_of=as_of
    ).total_months


def _years_verdict(months: int, required: Decimal) -> Verdict:
    if months >= required * 12:
        return "met"
    if months > 0 and Decimal(months) / 12 >= required * PARTIAL_YEARS_SHARE:
        return "partial"
    return "gap"


def years_match(
    identified: IdentifiedRequirement, roles: Sequence[RoleItem], *, as_of: date
) -> Match:
    """Verdict for a general or technology years requirement, from the roles' dates.

    General: all roles count. Technology: "Python and Rust" needs the years in both, so the
    verdict follows the one with the least; "Python or Go" (also "Python/Django", "Python, Go,
    or Java", "Python 或 Go") needs them in any one, so it follows the one with the most.
    Overlapping roles are counted once. Not the model's call.
    """
    requirement = identified.requirement
    assert requirement.years_min is not None
    roles = _counting(roles)
    kind = classify_years(requirement)
    if kind == "qualified":
        raise ValueError("a qualified years requirement needs the model")
    required = Decimal(str(requirement.years_min))
    needed = format(required.normalize(), "f")
    if kind == "general":
        groups = {"professional experience": list(roles)}
    else:
        groups = {}
        for name in sorted(terms_in(requirement.text)):
            wanted = term_spellings(name)
            groups[name] = [r for r in roles if wanted & {t.casefold() for t in r.tags}]
    months = {label: _role_months(group, as_of) for label, group in groups.items()}
    anywhere = kind == "technology" and technology_join(requirement) == "or"
    counted = max(months.values()) if anywhere else min(months.values())
    verdict = _years_verdict(counted, required)
    shown = ", ".join(f"{label} {months_to_years(m)}" for label, m in months.items())
    if len(months) == 1:
        detail = f"{shown} years"
    else:
        detail = f"{shown} years ({'the most' if anywhere else 'the least'} counts)"
    facts = f"{detail} vs {needed} required"
    if verdict == "gap":
        return Match(identified.id, "gap", (), facts, "dates")
    if anywhere:  # evidence: the technologies that reach the verdict
        used = [
            g for label, g in groups.items() if _years_verdict(months[label], required) == verdict
        ]
    else:
        used = list(groups.values())
    evidence = tuple(dict.fromkeys(r.id for group in used for r in group))
    return Match(identified.id, verdict, evidence, facts, "dates")


def limit_by_cited_roles(
    identified: IdentifiedRequirement,
    match: Match,
    candidates: Sequence[Candidate],
    roles: Sequence[RoleItem],
    *,
    as_of: date,
) -> Match:
    """For a qualified years requirement the model judged from evidence: the years its cited
    evidence covers cannot be less than the requirement says. The cited items' roles (the item
    itself if it is a role, else the roles at the same organisation) are measured; short of the
    requirement met becomes partial, short of half it becomes a gap."""
    years_min = identified.requirement.years_min
    if years_min is None or match.verdict == "gap":
        return match
    by_id = {c.id: c for c in candidates}
    orgs = {by_id[i].org.casefold() for i in match.evidence_item_ids if i in by_id and by_id[i].org}
    cited = [
        r for r in roles if r.id in match.evidence_item_ids or (r.org and r.org.casefold() in orgs)
    ]
    months = _role_months(cited, as_of)
    required = Decimal(str(years_min))
    limit = _years_verdict(months, required)
    order = {"gap": 0, "partial": 1, "met": 2}
    if order[limit] >= order[match.verdict]:
        return match
    needed = format(required.normalize(), "f")
    note = f"(The cited roles cover {months_to_years(months)} of the {needed} years required.)"
    reason = f"{match.reason} {note}"
    if limit == "gap":
        return Match(match.requirement_id, "gap", (), reason, match.source)
    return Match(match.requirement_id, limit, match.evidence_item_ids, reason, match.source)


def required_years(requirements: Sequence[Requirement]) -> float | None:
    """The years that decide the career window: the largest years_min among hard
    requirements, or None when none states one."""
    values = [r.years_min for r in requirements if r.type == "hard" and r.years_min is not None]
    return max(values) if values else None


def career_window(
    roles: Sequence[RoleItem], requirements: Sequence[Requirement], *, as_of: date
) -> tuple[CareerWindow, Decimal, Decimal]:
    """(window, recent years, total years) over all roles."""
    tenure = compute_tenure(
        [Period(r.period_start, r.period_end) for r in _counting(roles)], as_of=as_of
    )
    window = choose_window(tenure.recent_months, required_years(requirements))
    return window, tenure.recent_years, tenure.total_years


# --- score and recommendation -------------------------------------------------------------------


def overall_score(matches: Sequence[tuple[Requirement, Match]]) -> int:
    """0-100: hard requirements weigh 3, preferred 1; met counts 1, partial 0.5, gap 0."""
    if not matches:
        raise AssessmentError("no requirement was assessed")
    total = sum(WEIGHT[req.type] for req, _ in matches)
    earned = sum(WEIGHT[req.type] * VERDICT_VALUE[m.verdict] for req, m in matches)
    return int((Decimal(100) * earned / total).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def recommend(score: int, matches: Sequence[tuple[Requirement, Match]]) -> Recommendation:
    hard = [m for req, m in matches if req.type == "hard"]
    hard_gaps = sum(1 for m in hard if m.verdict == "gap")
    gap_share = Decimal(hard_gaps) / len(hard) if hard else Decimal(0)
    if score >= APPLY_SCORE and hard_gaps == 0:
        return "apply"
    if score >= APPLY_WITH_HARD_GAPS_SCORE and gap_share <= APPLY_MAX_HARD_GAP_SHARE:
        return "apply"
    if score >= PRACTICE_SCORE:
        return "apply_as_practice"
    return "skip"


def main_gaps(
    matches: Sequence[tuple[Requirement, Match]],
) -> list[tuple[Requirement, Match]]:
    """Gap requirements, hard ones first, in the order of the job description."""
    gaps = [(req, m) for req, m in matches if m.verdict == "gap"]
    return sorted(gaps, key=lambda pair: pair[0].type != "hard")


# --- the recruiter summary ----------------------------------------------------------------------

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?！？])\s+|(?<=[。！？])")


def count_sentences(text: str) -> int:
    """Sentences, ended by . ! ? followed by a space or 。！？ ("Python 3.12 is used." is one;
    an unterminated last sentence counts)."""
    return sum(1 for part in _SENTENCE_SPLIT.split(text.strip()) if part.strip())


@dataclass(frozen=True, slots=True)
class SummaryFacts:
    """What the summary may talk about; everything it names must come from here."""

    score: int
    recommendation: Recommendation
    window: CareerWindow
    recent_years: Decimal
    total_years: Decimal
    rows: tuple[tuple[Requirement, Match], ...]
    unchecked: tuple[Requirement, ...] = field(default_factory=tuple)

    def known_terms(self) -> set[str]:
        known: set[str] = set()
        for req, match in self.rows:
            known |= terms_in(f"{req.text} {req.source_span} {match.reason}")
        for req in self.unchecked:
            known |= terms_in(req.text)
        return known


def check_summary(text: str, facts: SummaryFacts) -> list[str]:
    problems = []
    if len(text) > SUMMARY_MAX_CHARS:
        problems.append(f"summary is longer than {SUMMARY_MAX_CHARS} characters")
    sentences = count_sentences(text)
    if not SUMMARY_MIN_SENTENCES <= sentences <= SUMMARY_MAX_SENTENCES:
        problems.append(
            f"summary has {sentences} sentences, needs {SUMMARY_MIN_SENTENCES} to "
            f"{SUMMARY_MAX_SENTENCES}"
        )
    if looks_like_instruction(text):
        problems.append("summary reads like an instruction to an AI")
    invented = terms_in(text) - facts.known_terms()
    if invented:
        problems.append(f"summary names {', '.join(sorted(invented))}, which the facts do not")
    return problems


def template_summary(facts: SummaryFacts) -> str:
    """A plain summary built from the facts alone: used when the model's summary fails its
    checks twice."""
    hard = [(r, m) for r, m in facts.rows if r.type == "hard"]
    met = sum(1 for _, m in hard if m.verdict == "met")
    partial = sum(1 for _, m in hard if m.verdict == "partial")
    first = (
        f"Score {facts.score} out of 100; recommendation: {facts.recommendation.replace('_', ' ')}."
    )
    second = (
        f"Of {len(hard)} hard requirement(s), {met} are met and {partial} partly met."
        if hard
        else "The posting states no hard requirements."
    )
    gaps = [r.text for r, _ in main_gaps(facts.rows)][:4]
    third = f"Main gaps: {'; '.join(gaps)}." if gaps else "No gaps were found."
    fourth = (
        f"Experience: {facts.total_years} years in total, {facts.recent_years} recent; the "
        f"suggested resume window is {facts.window.replace('_', ' ')}."
    )
    parts = [first, second, third, fourth]
    if facts.unchecked:
        parts.append(f"{len(facts.unchecked)} location or visa requirement(s) need a manual check.")
    return " ".join(parts)
