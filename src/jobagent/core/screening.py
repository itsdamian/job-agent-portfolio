"""First-pass screening of alert postings (spec 4.1, plan D6): everything is code.

A posting known only from an alert email (title, company, location, a snippet) is scored
0-100 from two parts: how well the experience database answers it (relevance, from the
retrieval hits) and how well it fits the search direction in job_preference. Hard filters
mark postings the user excluded; they stay in the list with their reasons. The one-line
reason is checked here too: it may only name technologies that appear in the tags of the
matched experience items.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from jobagent.core.dedupe import normalize_company
from jobagent.core.lexicon.terms import tech_terms
from jobagent.core.places import canonical_place, place_codes
from jobagent.core.preference import JobPreference
from jobagent.core.requirements import (
    looks_like_instruction,
    normalize_for_match,
    span_in_text,
    terms_in,
)
from jobagent.core.salary import parse_salary

SCREEN_VERSION = "2"  # 2: relevance from similarity, locations by order, state names
DEFAULT_RELEVANCE_WEIGHT = 0.6  # direction gets the rest (plan D6: 0.6 / 0.4)

# Relevance. search_experience always fills k results, and RRF gives a result that only one
# route found at rank 4 or lower a score that is mostly noise. A hit counts only when it was
# found by both routes, or by one route at rank 3 or better (1 / (60 + 3)).
MIN_HIT_SCORE = 1 / 63
TOP_HITS = 5
# Relevance is how close the best hits are to the posting, by the cosine similarity of the query
# and the experience item (BGE-M3). RRF scores cannot do this: they only keep ranks, so every query
# gets five "both routes" hits and the same score. Calibrated on 64 real alert postings against the
# real experience database: the mean similarity of the five best hits ran 0.44 (a project manager)
# to 0.63 (a backend engineer), most between 0.50 and 0.57. FLOOR scores 0, CEIL scores 100.
SIMILARITY_FLOOR = 0.45
SIMILARITY_CEIL = 0.62
# Each model has its own cosine scale: E5 puts everything between 0.8 and 0.9, so the bounds
# above would give every posting full marks. Its bounds are the same two points mapped by a
# rough linear fit of the five-best mean on a handful of job titles against the demo experience;
# other titles give a much looser fit, so read light-mode scores as coarser.
MODEL_SIMILARITY_BOUNDS = {"intfloat/multilingual-e5-small": (0.822, 0.870)}


def similarity_bounds(model: str | None) -> tuple[float, float]:
    """(floor, ceil) for an embedding model; BGE-M3's for one that was never measured."""
    return MODEL_SIMILARITY_BOUNDS.get(model or "", (SIMILARITY_FLOOR, SIMILARITY_CEIL))


MAX_REASON_CHARS = 200
NEUTRAL = 50  # a direction component the posting does not let us judge

_REMOTE = re.compile(r"\bremote\b|work\s+from\s+home|\bwfh\b|遠端|远程|遠距|居家")
_HYBRID = re.compile(r"\bhybrid\b|混合辦公|混合式|彈性遠端")
_ONSITE = re.compile(r"\bon[\s-]?site\b|in[\s-]office|現場|到辦公室")
# What may stand right before a word to deny it: "not remote", "No remote work", "non-remote",
# "not a fully remote role", "非遠端", "不是遠端", "無遠端", "不提供遠端".
_NEGATION = re.compile(
    r"(?:\bnot\s+(?:a\s+|an\s+|really\s+)?|\bno\s+|\bnon[-\s]?|\bnever\s+|\bwithout\s+"
    r"|非|不是|不提供|不接受|不需要|不需|無需|无需|不用|沒有|没有|無|免|不)\s*(?:fully\s+|completely\s+|100%\s*)?$"
)
_NEGATION_WINDOW = 24


def _affirmed(pattern: re.Pattern[str] | str, text: str) -> bool:
    """The pattern occurs in ``text`` at least once without a negation right before it.
    ``pattern`` as a string is a plain phrase (word boundaries at ASCII edges)."""
    folded = normalize_for_match(text)
    if isinstance(pattern, str):
        phrase = normalize_for_match(pattern)
        before = r"(?<![a-z0-9])" if re.fullmatch(r"[a-z0-9]", phrase[:1] or "-") else ""
        after = r"(?![a-z0-9])" if re.fullmatch(r"[a-z0-9]", phrase[-1:] or "-") else ""
        pattern = re.compile(f"{before}{re.escape(phrase)}{after}")
    for match in pattern.finditer(folded):
        prefix = folded[max(0, match.start() - _NEGATION_WINDOW) : match.start()]
        if not _NEGATION.search(prefix):
            return True
    return False


@dataclass(frozen=True, slots=True)
class PostingFacts:
    title: str
    company: str
    location: str | None = None
    salary_text: str | None = None
    snippet: str | None = None


@dataclass(frozen=True, slots=True)
class ScreenHit:
    """One retrieval hit: its fused RRF score and the tags of the experience item."""

    id: str
    score: float
    tags: tuple[str, ...]
    lexical_rank: int | None = None
    vector_rank: int | None = None
    similarity: float | None = None
    kind: str | None = None


@dataclass(frozen=True, slots=True)
class FilterResult:
    passed: bool
    reasons: tuple[str, ...] = ()


def _text(*parts: str | None) -> str:
    return " ".join(p for p in parts if p)


def work_mode(posting: PostingFacts) -> str | None:
    """ "remote", "hybrid", "onsite" if the posting says so, else None. Hybrid is looked for
    first ("hybrid, some remote days" is hybrid). A mode that is only mentioned to deny it
    ("This role is not remote", "No remote work") says nothing and gives None."""
    text = _text(posting.location, posting.title, posting.snippet)
    for mode, pattern in (("hybrid", _HYBRID), ("remote", _REMOTE), ("onsite", _ONSITE)):
        if _affirmed(pattern, text):
            return mode
    return None


def _mode_fits(preference: str, mode: str | None) -> bool | None:
    """Does the posting's mode suit the preferred one? None when either is unknown."""
    if mode is None or preference == "any":
        return None
    accepted = {
        "remote": {"remote"},
        "hybrid": {"hybrid", "remote"},
        "onsite": {"onsite"},
    }[preference]
    return mode in accepted


def location_rank(preference: JobPreference, posting: PostingFacts) -> int | None:
    """Position (0 is the first choice) of the best wanted location the posting fits, or None when
    it fits none; ``UNKNOWN_PLACE`` when the posting gives no location at all. A remote posting
    is not tied to a place: it takes the place of a listed remote entry ("遠端", "Remote"), else it
    fits first, and fits nothing for someone who wants on-site work. Cities and countries are
    understood (台灣 fits Kaohsiung, 新加坡 is Singapore, 澳洲 includes Sydney); other places
    are compared as text after 臺/台."""
    if not posting.location or not posting.location.strip():
        return UNKNOWN_PLACE
    if _affirmed(_REMOTE, posting.location):
        if preference.remote_preference == "onsite":
            return None
        for index, wanted in enumerate(preference.locations):
            if _REMOTE.search(normalize_for_match(wanted)):
                return index
        return 0
    named, with_parents = place_codes(posting.location)
    place = canonical_place(posting.location)
    for index, wanted in enumerate(preference.locations):
        if _REMOTE.search(normalize_for_match(wanted)):
            continue  # a remote entry is for remote postings
        wanted_codes, _ = place_codes(wanted)
        if wanted_codes:
            if wanted_codes & with_parents:
                return index
        elif span_in_text(canonical_place(wanted), place):
            return index
    return None


UNKNOWN_PLACE = -1


def _location_fits(preference: JobPreference, posting: PostingFacts) -> bool | None:
    """True/False for a stated location, None when the posting gives none."""
    rank = location_rank(preference, posting)
    return None if rank == UNKNOWN_PLACE else rank is not None


def location_score(preference: JobPreference, posting: PostingFacts) -> int:
    """How well the location fits, in the order the preference lists them: the first wanted place
    scores 100, each next one 20 less (never below 40 however long the list), a place not wanted 0,
    an unknown place 50. One wanted place scores 100, as it always did."""
    rank = location_rank(preference, posting)
    if rank == UNKNOWN_PLACE:
        return NEUTRAL
    if rank is None:
        return 0
    count = len(preference.locations)
    step = min(20.0, 60.0 / (count - 1)) if count > 1 else 0.0
    return int(Decimal(100 - rank * step) + Decimal("0.5"))


def _salary_fits(preference: JobPreference, posting: PostingFacts) -> bool | None:
    """Whether the best pay the posting offers reaches the floor; None if unreadable or in
    another currency."""
    floor = preference.min_salary
    parsed = parse_salary(posting.salary_text)
    if floor is None or parsed is None or parsed.currency != floor.currency:
        return None
    monthly = parsed.monthly()
    if monthly is None:
        return None
    wanted = {
        "month": Decimal(floor.amount),
        "year": Decimal(floor.amount) / 12,
        "hour": None,
    }[floor.period]
    if wanted is None:
        return None
    return monthly[1] >= wanted


def hard_filter(preference: JobPreference, posting: PostingFacts) -> FilterResult:
    """Apply the preference's hard filters (and only those). An unknown fact never excludes."""
    reasons: list[str] = []
    active = set(preference.hard_filters)
    haystack = _text(posting.title, posting.snippet)
    if "title_keywords" in active and not any(
        span_in_text(k, posting.title) for k in preference.title_keywords
    ):
        reasons.append("the title has none of the wanted keywords")
    if "exclude_keywords" in active:
        for keyword in preference.exclude_keywords:
            if _affirmed(keyword, haystack):
                reasons.append(f"mentions the excluded keyword {keyword!r}")
    if "exclude_companies" in active:
        company = normalize_company(posting.company)
        for excluded in preference.exclude_companies:
            if company and company == normalize_company(excluded):
                reasons.append(f"the company {excluded!r} is excluded")
    if "locations" in active and _location_fits(preference, posting) is False:
        reasons.append("the location is not one of the wanted locations")
    if "remote_preference" in active:
        if _mode_fits(preference.remote_preference, work_mode(posting)) is False:
            reasons.append(f"the work mode is not {preference.remote_preference}")
    if "min_salary" in active and _salary_fits(preference, posting) is False:
        reasons.append("the salary is below the minimum")
    return FilterResult(not reasons, tuple(reasons))


def direction_score(preference: JobPreference, posting: PostingFacts) -> int:
    """0-100: how well the posting fits the search direction. Each preference that is set
    contributes one component (100 fits, 0 does not, 50 cannot be told); the score is their
    mean, and 50 when nothing is set."""
    components: list[int] = []

    def add(fits: bool | None) -> None:
        components.append(NEUTRAL if fits is None else 100 if fits else 0)

    if preference.title_keywords:
        add(any(span_in_text(k, posting.title) for k in preference.title_keywords))
    if preference.exclude_keywords:
        haystack = _text(posting.title, posting.snippet)
        add(not any(_affirmed(k, haystack) for k in preference.exclude_keywords))
    if preference.locations:
        components.append(location_score(preference, posting))
    if preference.remote_preference != "any":
        add(_mode_fits(preference.remote_preference, work_mode(posting)))
    if preference.min_salary is not None:
        add(_salary_fits(preference, posting))
    if preference.exclude_companies:
        company = normalize_company(posting.company)
        add(
            not any(
                company and company == normalize_company(c) for c in preference.exclude_companies
            )
        )
    if preference.preferred_domains:
        text = _text(posting.title, posting.company, posting.snippet)
        add(any(span_in_text(d, text) for d in preference.preferred_domains))
    if not components:
        return NEUTRAL
    return int(Decimal(sum(components)) / len(components) + Decimal("0.5"))


def relevance_score(
    hits: Sequence[ScreenHit], model: str | None = None
) -> tuple[int, list[ScreenHit]]:
    """(0-100, the hits that counted): the five best hits that are not mere filler, each worth
    how close it is (the model's floor is 0, its ceiling 1); an empty slot, or a
    hit with no similarity, is worth 0."""
    counted = sorted((h for h in hits if _counts(h)), key=lambda h: (-h.score, h.id))[:TOP_HITS]
    floor, ceil = similarity_bounds(model)
    total = sum(_closeness(h.similarity, floor, ceil) for h in counted)
    return min(100, int(total / TOP_HITS * 100 + 0.5)), counted


def _closeness(similarity: float | None, floor: float, ceil: float) -> float:
    if similarity is None:
        return 0.0
    return min(1.0, max(0.0, (similarity - floor) / (ceil - floor)))


def _counts(hit: ScreenHit) -> bool:
    both = hit.lexical_rank is not None and hit.vector_rank is not None
    return both or hit.score >= MIN_HIT_SCORE


def final_score(relevance: int, direction: int, relevance_weight: float) -> int:
    if not 0 <= relevance_weight <= 1:
        raise ValueError("relevance_weight must be between 0 and 1")
    weight = Decimal(str(relevance_weight))
    return int(weight * relevance + (1 - weight) * direction + Decimal("0.5"))


# --- the one-line reason ------------------------------------------------------------------


def allowed_terms(hits: Sequence[ScreenHit]) -> set[str]:
    """Technology names the reason may use: those in the tags of the matched items."""
    return terms_in(" ".join(tag for h in hits for tag in h.tags))


def check_reason(reason: str, hits: Sequence[ScreenHit]) -> list[str]:
    problems = []
    if not reason.strip():
        problems.append("the reason is empty")
    if len(reason) > MAX_REASON_CHARS:
        problems.append(f"the reason is longer than {MAX_REASON_CHARS} characters")
    if "\n" in reason.strip():
        problems.append("the reason is not one line")
    if looks_like_instruction(reason):
        problems.append("the reason reads like an instruction to an AI")
    invented = terms_in(reason) - allowed_terms(hits)
    if invented:
        problems.append(f"the reason names {', '.join(sorted(invented))}, not in the matched tags")
    return problems


# Experience that says little about a role: a certificate or a degree is not what a posting is
# matched on. Their tags are not offered for the reason unless nothing else matched.
WEAK_KINDS = frozenset({"certification", "education"})
REASON_TAGS = 3


def reason_hits(hits: Sequence[ScreenHit]) -> list[ScreenHit]:
    """The hits whose tags may be named in a reason: not certificates or education, unless
    those are all there is."""
    strong = [h for h in hits if h.kind not in WEAK_KINDS]
    return strong or list(hits)


def _squash(text: str) -> str:
    return re.sub(r"\W+", "", normalize_for_match(text))


def _tag_technology(tag: str) -> str | None:
    """The lexicon term a tag is (by name or a spelling, ignoring - / and spaces), or None. Only an
    exact match counts: the tag "go-live" is not the language Go."""
    squashed = _squash(tag)
    for term in tech_terms():
        if squashed in {_squash(term.name), *(_squash(spelling) for spelling in term.spellings)}:
            return term.name
    return None


def reason_tags(hits: Sequence[ScreenHit], posting: PostingFacts | None = None) -> list[str]:
    """Up to three tags to name, best first: tags the posting's title or snippet also mentions,
    then known technologies, then the tags more matched items share (a tag of a single item, like
    a one-off setup, comes last)."""
    usable = reason_hits(hits)
    counts = Counter(tag for h in usable for tag in set(h.tags))
    text = _text(posting.title, posting.snippet) if posting else ""
    mentioned = terms_in(text)
    spaced = text.replace("-", " ").replace("_", " ")

    def priority(tag: str) -> tuple[int, int, int, str]:
        technology = _tag_technology(tag)
        in_posting = (
            (technology in mentioned)
            if technology
            else span_in_text(tag.replace("-", " ").replace("_", " "), spaced)
        )
        return (0 if in_posting else 1, 0 if technology else 1, -counts[tag], tag)

    return sorted(counts, key=priority)[:REASON_TAGS]


def template_reason(
    hits: Sequence[ScreenHit],
    *,
    passed: bool,
    filter_reasons: Sequence[str] = (),
    direction: int = NEUTRAL,
    posting: PostingFacts | None = None,
) -> str:
    """A reason built from facts only; used when no model reason passes its checks."""
    if not passed:
        return "Filtered out: " + "; ".join(filter_reasons) + "."
    if not hits:
        return "No close match with your experience."
    shown = reason_tags(hits, posting)
    fit = "direction fits" if direction >= 67 else "direction differs" if direction < 34 else ""
    return f"Matches your {', '.join(shown)} experience" + (f"; {fit}." if fit else ".")
