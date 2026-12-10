"""Job-description parsing (spec 4.2, plan D7): the model lists requirements, code checks them.

One structured call extracts the requirements. Every one must quote the job description
verbatim (``source_span``) and survive the checks in ``core.requirements``. If anything fails
the call is repeated once with the failing quotes pointed out; what still fails afterwards is
set aside as ``rejected`` and the result is flagged ``needs_review`` for a person. A rejected
requirement is never stored or used by the fit assessment.

The JD goes to the model only inside an untrusted-data block, so text in it that looks like
instructions is data. It cannot be filtered out by code, which is why the checks above exist
and why the parse eval includes injection cases.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from jobagent.core.requirements import (
    MAX_SPAN_CHARS,
    Requirement,
    check_requirement,
    has_visible_text,
    normalize_for_match,
)
from jobagent.llm.base import (
    DataBlock,
    Instruction,
    LLMProvider,
    LLMResponseError,
    LLMUsage,
    UserBlock,
)
from jobagent.llm.prompts import Prompt

PROMPT_NAME = "parse_jd"
MAX_JD_CHARS = 30_000
MAX_REQUIREMENTS = 60
ATTEMPTS = 2  # the first call plus one retry (spec 4.2)
# Measured with the main model at low effort: about 55 output tokens per requirement (19
# requirements: 1,050), so MAX_REQUIREMENTS of them need about 3,300. Room for thinking on top.
MAX_TOKENS = 8000


class JDRequirements(BaseModel):
    """What the model returns."""

    requirements: list[Requirement] = Field(max_length=MAX_REQUIREMENTS)


class JDTooLongError(ValueError):
    """The text is longer than a job description can reasonably be."""


@dataclass(frozen=True, slots=True)
class RejectedRequirement:
    """A requirement the checks refused, kept so a person can see what was dropped."""

    requirement: Requirement
    problems: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ParsedJD:
    requirements: list[Requirement]  # every one verified against the JD
    rejected: list[RejectedRequirement] = field(default_factory=list)
    status: Literal["ok", "needs_review"] = "ok"
    review_reasons: tuple[str, ...] = ()
    attempts: int = 1
    prompt_label: str = ""  # parse_jd.md@<git hash>, for the trace
    usage: tuple[LLMUsage, ...] = ()


def parse_jd(
    provider: LLMProvider,
    prompt: Prompt,
    jd_text: str,
    *,
    model: str,
    company: str | None = None,
) -> ParsedJD:
    """Extract and verify the requirements of ``jd_text``.

    ``company`` is context for the model only and is not part of what gets verified. LLM
    failures other than an unusable answer (refusal, truncation, connection) propagate: the
    caller stops and can retry later. An unusable answer counts as a failed attempt.
    """
    if not has_visible_text(jd_text):
        raise ValueError("the job description is empty")
    if len(jd_text) > MAX_JD_CHARS:
        raise JDTooLongError(f"the job description is longer than {MAX_JD_CHARS} characters")

    base: list[UserBlock] = [
        Instruction("Extract the requirements from the job description below."),
    ]
    if company and company.strip():
        base.append(DataBlock("company", company.strip()[:200]))
    base.append(DataBlock("job_description", jd_text))

    blocks = base
    best_valid: list[Requirement] = []
    best_rejected: list[RejectedRequirement] = []
    reasons: list[str] = []
    usages: list[LLMUsage] = []
    answered = False

    for attempt in range(1, ATTEMPTS + 1):
        try:
            result = provider.structured(
                prompt.system,
                blocks,
                JDRequirements,
                model=model,
                effort="low",
                max_tokens=MAX_TOKENS,
            )
        except LLMResponseError as exc:
            if exc.usage:  # a billed attempt whose answer was unusable still counts
                usages.append(exc.usage)
            reasons.append(f"attempt {attempt}: the model's answer was unusable")
            continue
        answered = True
        usages.append(result.usage)
        valid, rejected = _verify(result.output.requirements, jd_text)
        if valid and not rejected:
            return _result(valid, [], "ok", (), attempt, prompt, usages)
        if len(valid) >= len(best_valid):  # keep the better of the attempts
            best_valid, best_rejected = valid, rejected
        reasons.append(
            f"attempt {attempt}: "
            + (f"{len(rejected)} requirement(s) failed the checks" if rejected else "none found")
        )
        blocks = [*base, *_feedback(rejected)]

    if answered:
        if not best_valid:
            reasons.append("no verified requirement was found")
        if best_rejected:
            reasons.append(f"{len(best_rejected)} unverifiable requirement(s) were dropped")
    return _result(best_valid, best_rejected, "needs_review", reasons, ATTEMPTS, prompt, usages)


def _result(
    valid: list[Requirement],
    rejected: list[RejectedRequirement],
    status: Literal["ok", "needs_review"],
    reasons: Sequence[str],
    attempts: int,
    prompt: Prompt,
    usages: list[LLMUsage],
) -> ParsedJD:
    return ParsedJD(
        valid, rejected, status, tuple(reasons), attempts, prompt.trace_label, tuple(usages)
    )


def _verify(
    requirements: list[Requirement], jd_text: str
) -> tuple[list[Requirement], list[RejectedRequirement]]:
    valid, rejected = [], []
    seen: set[tuple[str, str]] = set()
    for requirement in requirements:
        problems = check_requirement(requirement, jd_text)
        if problems:
            rejected.append(RejectedRequirement(requirement, tuple(problems)))
            continue
        # The same requirement twice (same wording, same quote) is kept once.
        key = (normalize_for_match(requirement.text), normalize_for_match(requirement.source_span))
        if key not in seen:
            seen.add(key)
            valid.append(requirement)
    return valid, rejected


def _feedback(rejected: list[RejectedRequirement]) -> list[UserBlock]:
    """What to tell the model on the retry. The quotes it got wrong go in a data block (they
    are model output, possibly shaped by the JD), the instruction around them is ours."""
    if not rejected:
        return [
            Instruction(
                "Your previous answer contained no requirements. Read the job description "
                "again and list every requirement it states, quoting each one."
            )
        ]
    lines = []
    for item in rejected:
        span = unicodedata.normalize("NFKC", item.requirement.source_span)[: MAX_SPAN_CHARS + 50]
        lines.append(f"- {span!r}: {'; '.join(item.problems)}")
    return [
        Instruction(
            "Your previous answer had requirements that failed the checks below. Return the "
            "complete list again: every source_span must be copied exactly from the job "
            "description, years_min only when its number is written in source_span, and text "
            "may only name technologies that source_span contains. Drop a requirement you "
            "cannot quote."
        ),
        DataBlock("failed_checks", "\n".join(lines)),
    ]
