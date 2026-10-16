"""claim_supported: an LLM judge checks what the bullets claim (spec section 5, plan D2, D8).

The model splits each bullet into statements and says YES or NO to each against the experience
items the bullet cites. Everything that can be checked by code is: the judge model must differ
from the generating model; a bullet that was not judged, a judge that skipped a number or a
technology of the bullet, a YES with no valid evidence or whose evidence the bullet does not cite,
and wording that addresses an AI system are all treated as "not supported". Only the semantic
YES/NO is the model's call.

Bullets and sources go to the judge inside an untrusted-data block.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from jobagent.core.requirements import looks_like_instruction, normalize_for_match
from jobagent.core.validators import Context, Finding, ResumeDraft, SourceItems
from jobagent.core.validators.numbers_grounded import quantities
from jobagent.core.validators.tech_grounded import spellings_of, technologies_in
from jobagent.core.validators.types import cited_items, shown
from jobagent.llm.base import (
    DataBlock,
    Instruction,
    LLMMaxTokensError,
    LLMProvider,
    LLMRefusalError,
    LLMResponseError,
)
from jobagent.llm.prompts import Prompt

NAME = "claim_supported"
PROMPT_NAME = "claim_judge"
MAX_BULLETS = 40
MAX_TOKENS = 8000
ATTEMPTS = 2  # the first call plus one retry when the answer is unusable
_OPENAI = re.compile(r"(gpt-|chatgpt-|o\d)")


class StatementVerdict(BaseModel):
    statement: str = Field(min_length=1, max_length=400)
    verdict: Literal["YES", "NO"]
    evidence_item_ids: list[str] = Field(default_factory=list, max_length=8)
    reason: str = Field(max_length=400)


class BulletVerdict(BaseModel):
    bullet_index: int = Field(ge=0)
    statements: list[StatementVerdict] = Field(max_length=20)


class ClaimVerdicts(BaseModel):
    bullets: list[BulletVerdict] = Field(max_length=MAX_BULLETS * 2)


class JudgeConfigError(ValueError):
    """The judge model cannot be used: unset with no usable fallback, or the same as the model
    that wrote the resume (D2: a model must not grade its own work)."""


def vendor_of(model: str) -> str:
    if model.startswith("claude-"):
        return "anthropic"
    if _OPENAI.match(model):
        return "openai"
    return "unknown"


@dataclass(frozen=True, slots=True)
class JudgeChoice:
    model: str
    fallback: bool  # JOBAGENT_JUDGE_MODEL was not set: the small model stands in
    same_vendor: bool  # the judge is from the vendor of the generating model


def choose_judge(
    generation_model: str, judge_model: str | None, small_model: str | None = None
) -> JudgeChoice:
    """The judge for a resume written by ``generation_model``. An explicit judge must differ from
    it. Without one the small model is used if it differs; that and a judge from the generating
    model's own vendor are reported, never silent."""
    generator = generation_model.strip().casefold()
    explicit = (judge_model or "").strip()
    if explicit:
        if explicit.casefold() == generator:
            raise JudgeConfigError(
                "the claim_supported judge model must differ from the generating model "
                "(JOBAGENT_JUDGE_MODEL equals JOBAGENT_MAIN_MODEL)"
            )
        chosen, fallback = explicit, False
    else:
        stand_in = (small_model or "").strip()
        if not stand_in or stand_in.casefold() == generator:
            raise JudgeConfigError(
                "JOBAGENT_JUDGE_MODEL is not set and the small model cannot stand in (it is "
                "missing or the same as the generating model)"
            )
        chosen, fallback = stand_in, True
    return JudgeChoice(chosen, fallback, vendor_of(chosen) == vendor_of(generation_model))


class ClaimSupportedJudge:
    """The claim_supported validator: ``(draft, items, context) -> findings`` like the others."""

    def __init__(
        self,
        provider: LLMProvider,
        prompt: Prompt,
        choice: JudgeChoice,
        *,
        generation_model: str,
    ) -> None:
        if choice.model.strip().casefold() == generation_model.strip().casefold():
            raise JudgeConfigError(
                "the claim_supported judge model must differ from the generating model"
            )
        self._provider = provider
        self._prompt = prompt
        self.choice = choice
        self.trace_label = prompt.trace_label

    def __call__(self, draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
        findings: list[Finding] = []
        notes = self._notes()
        asked = _bullets_to_judge(draft, items)
        if not asked:
            return notes
        verdicts = self._ask(asked, {i: draft.bullets[i].text for i in asked}, items)
        for index, cited_ids in asked.items():
            findings.extend(_check(index, draft.bullets[index].text, verdicts, cited_ids, items))
        return [*sorted(findings, key=lambda f: f.bullet_index or 0), *notes]

    def _notes(self) -> list[Finding]:
        parts = []
        if self.choice.fallback:
            parts.append("JOBAGENT_JUDGE_MODEL is not set, so the small model judges")
        if self.choice.same_vendor:
            parts.append("the judge is from the same vendor as the generating model")
        if not parts:
            return []
        return [
            Finding(
                NAME,
                None,
                "warn",
                f"claim_supported was judged by {self.choice.model}: {'; '.join(parts)}; set "
                "JOBAGENT_JUDGE_MODEL to a model of another vendor for an independent check",
            )
        ]

    def _ask(
        self, asked: dict[int, tuple[str, ...]], texts: dict[int, str], items: SourceItems
    ) -> dict[int, BulletVerdict]:
        """The judge's verdicts by bullet index; empty when it could not be asked or understood
        (every bullet is then reported as not judged)."""
        payload = [
            {
                "index": index,
                "bullet": texts[index],
                "sources": [_source(items[i]) for i in cited],
            }
            for index, cited in asked.items()
        ]
        blocks = [
            Instruction("Check the bullets below against their sources."),
            DataBlock("claims", json.dumps(payload, ensure_ascii=False)),
        ]
        for _ in range(ATTEMPTS):
            try:
                result = self._provider.structured(
                    self._prompt.system,
                    blocks,
                    ClaimVerdicts,
                    model=self.choice.model,
                    effort="low",
                    max_tokens=MAX_TOKENS,
                )
            except LLMResponseError:
                continue
            except (LLMRefusalError, LLMMaxTokensError):
                return {}
            by_index: dict[int, BulletVerdict] = {}
            for entry in result.output.bullets:
                by_index.setdefault(entry.bullet_index, entry)  # the first answer for a bullet
            return by_index
        return {}


def _source(item) -> dict[str, object]:
    return {
        "id": item.id,
        "kind": item.kind,
        "org": item.org,
        "period": f"{item.period_start or ''} - {item.period_end or ''}".strip(" -"),
        "status": item.status,
        "text": item.text,
        "tags": list(item.tags),
    }


def _bullets_to_judge(draft: ResumeDraft, items: SourceItems) -> dict[int, tuple[str, ...]]:
    """{bullet index: cited ids that exist} for the bullets the judge can say something about. A
    bullet with no existing source is source_exists' to block, not the judge's."""
    asked: dict[int, tuple[str, ...]] = {}
    for index, bullet in enumerate(draft.bullets[:MAX_BULLETS]):
        cited = tuple(i.id for i in cited_items(bullet.source_item_ids, items))
        if cited and bullet.text.strip():
            asked[index] = cited
    return asked


def _check(
    index: int,
    bullet: str,
    verdicts: dict[int, BulletVerdict],
    cited_ids: Sequence[str],
    items: SourceItems,
) -> list[Finding]:
    verdict = verdicts.get(index)
    if verdict is None or not verdict.statements:
        return [
            Finding(
                NAME,
                index,
                "block",
                "the judge did not check this bullet; it counts as not supported",
            )
        ]
    findings = []
    allowed = set(cited_ids)
    unsupported: list[str] = []
    for statement in verdict.statements:
        problem = _problem(statement, allowed)
        if statement.verdict == "NO":
            unsupported.append(f"{shown(statement.statement)} ({shown(statement.reason, 100)})")
        elif problem:
            unsupported.append(f"{shown(statement.statement)} ({problem})")
    if unsupported:
        findings.append(
            Finding(
                NAME,
                index,
                "block",
                "not supported by the cited items: " + "; ".join(unsupported),
            )
        )
    missed = _not_covered(bullet, verdict, items, cited_ids)
    if missed:
        findings.append(
            Finding(
                NAME,
                index,
                "block",
                f"the judge's statements leave out {', '.join(shown(m) for m in missed)} of the "
                "bullet, so it was not checked in full",
            )
        )
    return findings


def _problem(statement: StatementVerdict, allowed: set[str]) -> str | None:
    """Why a YES does not count, or None."""
    if looks_like_instruction(statement.statement) or looks_like_instruction(statement.reason):
        return "the judge's answer contains an instruction"
    evidence = set(statement.evidence_item_ids)
    if not evidence:
        return "the judge cited no evidence"
    if not evidence <= allowed:
        return "the judge cited an item the bullet does not cite"
    return None


def _not_covered(
    bullet: str, verdict: BulletVerdict, items: SourceItems, cited_ids: Sequence[str]
) -> list[str]:
    """The numbers and technologies of the bullet that no statement mentions."""
    stated = normalize_for_match(" ".join(s.statement for s in verdict.statements))
    tags = [tag for i in cited_ids for tag in items[i].tags]
    missed = []
    for quantity in quantities(bullet, tags):
        if normalize_for_match(quantity.written) not in stated:
            missed.append(quantity.written)
    for name in sorted(technologies_in(bullet)):
        spellings = {name, *spellings_of(name)}
        if not any(normalize_for_match(s) in stated for s in spellings):
            missed.append(name)
    return missed
