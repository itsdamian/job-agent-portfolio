"""Fit assessment (spec 4.3, plan D7): ordinary functions, no agent loop.

For each requirement the program fetches candidate evidence from the experience database, the
model judges the requirement against those candidates only, and code checks every verdict
(``core.fit``). Years requirements, the score, the recommendation and the career window are
computed from data. The model then phrases the recruiter summary from the finished facts.

Failures degrade, they do not pass: a verdict that cites evidence outside the candidates, or
none, is retried once with the problem named; if it is still wrong the requirement becomes a
gap. A summary that fails its checks twice is replaced by a plain template.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from jobagent.core.fit import (
    UNCHECKED_CATEGORIES,
    AssessmentError,
    Candidate,
    IdentifiedRequirement,
    Judgement,
    Judgements,
    Match,
    Recommendation,
    RoleItem,
    Summary,
    SummaryFacts,
    accept_judgement,
    career_window,
    check_judgement,
    check_summary,
    classify_years,
    gap_match,
    limit_by_cited_roles,
    main_gaps,
    overall_score,
    recommend,
    template_summary,
    years_match,
)
from jobagent.core.years import CareerWindow
from jobagent.llm.base import (
    DataBlock,
    Instruction,
    LLMProvider,
    LLMResponseError,
    LLMUsage,
    UserBlock,
)
from jobagent.llm.prompts import Prompt
from jobagent.retrieval.search import SearchHit

JUDGE_PROMPT = "fit_judge"
SUMMARY_PROMPT = "fit_summary"
CANDIDATES_PER_REQUIREMENT = 6
ATTEMPTS = 2  # the first call plus one retry
# Measured with the main model at medium effort: the judge writes about 130 output tokens per
# requirement (19 requirements: 2,430) and the summary about 350 (limit 2,000). A posting can have
# up to MAX_REQUIREMENTS = 60 requirements, which is about 7,800 tokens: the limit is twice that.
JUDGE_MAX_TOKENS = 16000
SUMMARY_MAX_TOKENS = 2000

# Given a requirement's text, the best experience items for it (a bound search_experience).
Search = Callable[[str], Sequence[SearchHit]]


@dataclass(frozen=True, slots=True)
class FitResult:
    overall_score: int
    recommendation: Recommendation
    summary: str
    summary_source: str  # "model" | "template"
    career_window: CareerWindow
    recent_years: Decimal
    total_years: Decimal
    matches: tuple[Match, ...]  # one per matched requirement, in posting order
    unchecked: tuple[IdentifiedRequirement, ...]  # location / visa: not scored
    gaps: tuple[int, ...]  # requirement ids of the main gaps, hard first
    model: str
    prompt_version: str
    usage: tuple[LLMUsage, ...] = field(default_factory=tuple)


def assess_fit(
    provider: LLMProvider,
    judge_prompt: Prompt,
    summary_prompt: Prompt,
    requirements: Sequence[IdentifiedRequirement],
    search: Search,
    roles: Sequence[RoleItem],
    *,
    model: str,
    as_of: date,
) -> FitResult:
    """Assess the candidate against verified ``requirements``.

    ``search`` returns candidate evidence for a requirement's text; ``roles`` are all work
    roles (for years and the career window); ``as_of`` is explicit so results are
    reproducible. LLM failures other than an unusable answer propagate.
    """
    usages: list[LLMUsage] = []
    matchable = [r for r in requirements if r.requirement.category not in UNCHECKED_CATEGORIES]
    unchecked = tuple(r for r in requirements if r.requirement.category in UNCHECKED_CATEGORIES)
    if not matchable:
        raise AssessmentError("the posting has no requirement that experience can answer")

    matches: dict[int, Match] = {}
    to_judge: list[tuple[IdentifiedRequirement, list[Candidate]]] = []
    for identified in matchable:
        years_min = identified.requirement.years_min
        if years_min is not None and classify_years(identified.requirement) != "qualified":
            matches[identified.id] = years_match(identified, roles, as_of=as_of)
            continue
        candidates = [_candidate(hit) for hit in search(identified.requirement.text)]
        candidates = candidates[:CANDIDATES_PER_REQUIREMENT]
        if not candidates:
            matches[identified.id] = gap_match(
                identified, "No experience item was found for this requirement.", "no_candidates"
            )
        else:
            to_judge.append((identified, candidates))

    matches.update(
        _judge(provider, judge_prompt, to_judge, roles, model=model, as_of=as_of, usages=usages)
    )

    ordered = [(r.requirement, matches[r.id]) for r in matchable]
    window, recent_years, total_years = career_window(
        roles, [r.requirement for r in requirements], as_of=as_of
    )
    score = overall_score(ordered)
    recommendation = recommend(score, ordered)
    facts = SummaryFacts(
        score=score,
        recommendation=recommendation,
        window=window,
        recent_years=recent_years,
        total_years=total_years,
        rows=tuple(ordered),
        unchecked=tuple(r.requirement for r in unchecked),
    )
    summary, source = _summarise(provider, summary_prompt, facts, model=model, usages=usages)
    gaps = tuple(m.requirement_id for _, m in main_gaps(ordered))
    return FitResult(
        overall_score=score,
        recommendation=recommendation,
        summary=summary,
        summary_source=source,
        career_window=window,
        recent_years=recent_years,
        total_years=total_years,
        matches=tuple(matches[r.id] for r in matchable),
        unchecked=unchecked,
        gaps=gaps,
        model=model,
        prompt_version=f"{judge_prompt.trace_label} {summary_prompt.trace_label}",
        usage=tuple(usages),
    )


def _candidate(hit: SearchHit) -> Candidate:
    return Candidate(hit.id, hit.kind, hit.org, hit.text, tuple(hit.tags), hit.status)


# --- judging ------------------------------------------------------------------------------------

Pending = list[tuple[IdentifiedRequirement, list[Candidate]]]


def _judge(
    provider: LLMProvider,
    prompt: Prompt,
    pending: Pending,
    roles: Sequence[RoleItem],
    *,
    model: str,
    as_of: date,
    usages: list[LLMUsage],
) -> dict[int, Match]:
    """Verdicts for ``pending``: one batched call, then one retry for the requirements whose
    verdict failed its checks; whatever is still wrong becomes a gap."""
    accepted: dict[int, Match] = {}
    problems: dict[int, list[str]] = {}  # by requirement id, from the previous attempt
    remaining = pending
    for _ in range(ATTEMPTS):
        if not remaining:
            break
        try:
            result = provider.structured(
                prompt.system,
                _judge_blocks(remaining, problems),
                Judgements,
                model=model,
                effort="medium",
                max_tokens=JUDGE_MAX_TOKENS,
            )
        except LLMResponseError as exc:
            if exc.usage:
                usages.append(exc.usage)
            problems = {r.id: ["the answer could not be read"] for r, _ in remaining}
            continue
        usages.append(result.usage)
        found, problems = _check_batch(result.output.judgements, remaining, roles, as_of)
        accepted.update(found)
        remaining = [entry for entry in remaining if entry[0].id not in accepted]
    for identified, _ in remaining:
        accepted[identified.id] = gap_match(
            identified,
            "No valid, evidenced judgement was obtained after one retry; treated as a gap.",
            "fallback",
        )
    return accepted


def _judge_blocks(pending: Pending, problems: dict[int, list[str]]) -> list[UserBlock]:
    """The request: requirements numbered 0.. within this call, each with its candidates."""
    entries = [
        {
            "index": index,
            "text": identified.requirement.text,
            "type": identified.requirement.type,
            "category": identified.requirement.category,
            "source_span": identified.requirement.source_span,
            "years_min": identified.requirement.years_min,
            "candidates": [
                {
                    "id": c.id,
                    "kind": c.kind,
                    "org": c.org,
                    "status": c.status,
                    "text": c.text,
                    "tags": list(c.tags),
                }
                for c in candidates
            ],
        }
        for index, (identified, candidates) in enumerate(pending)
    ]
    blocks: list[UserBlock] = [
        Instruction("Judge each requirement against its candidates, as instructed."),
        DataBlock("assessment_input", json.dumps({"requirements": entries}, ensure_ascii=False)),
    ]
    if problems:
        lines = [
            f"requirement {index}: {'; '.join(problems.get(identified.id, ['no judgement']))}"
            for index, (identified, _) in enumerate(pending)
        ]
        blocks.append(
            Instruction(
                "Your previous judgements for these requirements failed the checks listed "
                "below. Judge them again: cite only candidate ids offered for the same "
                "requirement, and give met or partial only with evidence."
            )
        )
        blocks.append(DataBlock("failed_checks", "\n".join(lines)))
    return blocks


def _check_batch(
    judgements: Sequence[Judgement], pending: Pending, roles: Sequence[RoleItem], as_of: date
) -> tuple[dict[int, Match], dict[int, list[str]]]:
    """Split the model's answer into accepted matches and per-requirement problems."""
    by_index: dict[int, list[Judgement]] = {}
    for judgement in judgements:
        by_index.setdefault(judgement.requirement_index, []).append(judgement)
    accepted: dict[int, Match] = {}
    problems: dict[int, list[str]] = {}
    for index, (identified, candidates) in enumerate(pending):
        given = by_index.get(index, [])
        if not given:
            problems[identified.id] = ["no judgement was returned"]
        elif len(given) > 1:
            problems[identified.id] = ["the requirement was judged more than once"]
        else:
            issues = check_judgement(given[0], identified.requirement, candidates)
            if issues:
                problems[identified.id] = issues
            else:
                match = accept_judgement(identified, given[0], candidates)
                accepted[identified.id] = limit_by_cited_roles(
                    identified, match, candidates, roles, as_of=as_of
                )
    return accepted, problems


# --- the summary --------------------------------------------------------------------------------


def _summarise(
    provider: LLMProvider,
    prompt: Prompt,
    facts: SummaryFacts,
    *,
    model: str,
    usages: list[LLMUsage],
) -> tuple[str, str]:
    """(summary, "model" | "template"): the model's text if it passes its checks within two
    attempts, else a template built from the facts."""
    issues: list[str] = []
    for _ in range(ATTEMPTS):
        blocks: list[UserBlock] = [
            Instruction("Write the recruiter summary for the assessment below."),
            DataBlock("assessment", _facts_json(facts)),
        ]
        if issues:
            blocks.append(
                Instruction(
                    "Your previous summary failed these checks; write it again: "
                    + "; ".join(issues)
                    + "."
                )
            )
        try:
            result = provider.structured(
                prompt.system,
                blocks,
                Summary,
                model=model,
                effort="medium",
                max_tokens=SUMMARY_MAX_TOKENS,
            )
        except LLMResponseError as exc:
            if exc.usage:
                usages.append(exc.usage)
            issues = ["the answer could not be read"]
            continue
        usages.append(result.usage)
        text = result.output.summary.strip()
        issues = check_summary(text, facts)
        if not issues:
            return text, "model"
    return template_summary(facts), "template"


def _facts_json(facts: SummaryFacts) -> str:
    return json.dumps(
        {
            "score": facts.score,
            "recommendation": facts.recommendation,
            "experience": {
                "total_years": str(facts.total_years),
                "recent_years": str(facts.recent_years),
                "resume_window": facts.window,
            },
            "requirements": [
                {
                    "text": req.text,
                    "type": req.type,
                    "verdict": match.verdict,
                    "reason": match.reason,
                }
                for req, match in facts.rows
            ],
            "manual_checks": [req.text for req in facts.unchecked],
        },
        ensure_ascii=False,
    )
