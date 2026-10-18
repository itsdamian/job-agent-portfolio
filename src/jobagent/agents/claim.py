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
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from jobagent.core.lexicon.terms import english_stopwords
from jobagent.core.requirements import looks_like_instruction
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
from jobagent.retrieval.tokenize import tokenize

NAME = "claim_supported"
PROMPT_NAME = "claim_judge"
MAX_BULLETS = 40
# One call judges at most CHUNK bullets. Measured with the small model: ten two-clause bullets took
# 4,700 output tokens (about 470 each), so 40 in one call were cut off at 8,000 and every bullet
# came back "not judged". Ten per call leaves 2.5x headroom, and a cut-off costs only its chunk.
CHUNK = 10
MAX_TOKENS = 12000
ATTEMPTS = 2  # the first call plus one retry when the answer is unusable
_OPENAI = re.compile(r"(gpt-|chatgpt-|o\d)")


class StatementVerdict(BaseModel):
    statement: str = Field(min_length=1, max_length=400)
    verdict: Literal["YES", "NO"]
    evidence_item_ids: list[str] = Field(default_factory=list, max_length=8)
    reason: str = Field(max_length=400)


class BulletVerdict(BaseModel):
    bullet_index: int = Field(ge=0)
    # The judge's own statement that its statements together say everything the bullet says.
    covers_full_bullet: bool
    statements: list[StatementVerdict] = Field(max_length=20)


class ClaimVerdicts(BaseModel):
    bullets: list[BulletVerdict] = Field(max_length=MAX_BULLETS * 2)


class JudgeConfigError(ValueError):
    """The judge model cannot be used: unset with no usable fallback, or the same as the model
    that wrote the resume (D2: a model must not grade its own work)."""


_DATE_SUFFIX = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$")


def canonical_model(model: str) -> str:
    """One spelling of a model name for comparing: lower case, no provider prefix
    ("anthropic/claude-..."), no trailing date (-20260101, -2026-01-01), "." and "-" the same
    ("claude-opus-5.5" is "claude-opus-5-5")."""
    name = model.strip().casefold().rsplit("/", 1)[-1].replace(".", "-")
    return _DATE_SUFFIX.sub("", name)


def vendor_of(model: str) -> str:
    stripped = model.strip().casefold()
    prefix = stripped.rsplit("/", 1)[0] if "/" in stripped else ""
    if prefix in ("anthropic", "openai"):
        return prefix
    name = canonical_model(model)
    if name.startswith("claude-"):
        return "anthropic"
    if _OPENAI.match(name):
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
    generator = canonical_model(generation_model)
    explicit = (judge_model or "").strip()
    if explicit:
        if canonical_model(explicit) == generator:
            raise JudgeConfigError(
                "the claim_supported judge model must differ from the generating model "
                "(JOBAGENT_JUDGE_MODEL equals JOBAGENT_MAIN_MODEL)"
            )
        chosen, fallback = explicit, False
    else:
        stand_in = (small_model or "").strip()
        if not stand_in or canonical_model(stand_in) == generator:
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
        if canonical_model(choice.model) == canonical_model(generation_model):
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
        asked, skipped = _bullets_to_judge(draft, items)
        findings.extend(
            Finding(
                NAME, index, "block", "too many bullets, not judged; it counts as not supported"
            )
            for index in skipped
        )
        if asked:
            verdicts = self._ask(asked, {i: draft.bullets[i].text for i in asked}, items)
            for index, cited_ids in asked.items():
                findings.extend(
                    _check(index, draft.bullets[index].text, verdicts, cited_ids, items)
                )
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
    ) -> dict[int, list[BulletVerdict]]:
        """Every verdict the judge gave, by bullet index (a bullet may be answered more than
        once); empty when it could not be asked or understood (every bullet is then reported as
        not judged)."""
        by_index: dict[int, list[BulletVerdict]] = {}
        entries = list(asked.items())
        for start in range(0, len(entries), CHUNK):
            chunk = dict(entries[start : start + CHUNK])
            for index, answers in self._ask_chunk(chunk, texts, items).items():
                by_index[index] = answers
        return by_index

    def _ask_chunk(
        self, asked: dict[int, tuple[str, ...]], texts: dict[int, str], items: SourceItems
    ) -> dict[int, list[BulletVerdict]]:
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
            by_index: dict[int, list[BulletVerdict]] = {}
            for entry in result.output.bullets:
                if entry.bullet_index in asked:  # an answer about a bullet of another call is noise
                    by_index.setdefault(entry.bullet_index, []).append(entry)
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


def _bullets_to_judge(
    draft: ResumeDraft, items: SourceItems
) -> tuple[dict[int, tuple[str, ...]], list[int]]:
    """({bullet index: cited ids that exist} to ask about, indexes past the limit). A bullet with
    no existing source is source_exists' to block, not the judge's; one past ``MAX_BULLETS`` is
    not judged and must not pass unseen."""
    asked: dict[int, tuple[str, ...]] = {}
    skipped: list[int] = []
    for index, bullet in enumerate(draft.bullets):
        cited = tuple(i.id for i in cited_items(bullet.source_item_ids, items))
        if not cited or not bullet.text.strip():
            continue
        if len(asked) >= MAX_BULLETS:
            skipped.append(index)
        else:
            asked[index] = cited
    return asked, skipped


def _check(
    index: int,
    bullet: str,
    verdicts: dict[int, list[BulletVerdict]],
    cited_ids: Sequence[str],
    items: SourceItems,
) -> list[Finding]:
    answers = verdicts.get(index, [])
    statements = [s for answer in answers for s in answer.statements]
    if not statements:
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
    for statement in statements:  # every answer for the bullet counts, the worst one decides
        problem = _problem(statement, allowed)
        if statement.verdict != "YES":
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
    if not all(answer.covers_full_bullet for answer in answers):
        findings.append(
            Finding(
                NAME,
                index,
                "block",
                "the judge says its statements do not cover the whole bullet, so it was not "
                "checked in full",
            )
        )
    missed = _not_covered(bullet, statements)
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


MIN_WORD_COVERAGE = 0.7
_NUMBER_BOUNDARY = r"(?<![\d.,])(?:{})(?![\d]|[.,]\d)"


_CJK_FUNCTION_WORDS = frozenset("的了在與和及並之以為於等對將把被是也都而及其")


def _content_words(text: str) -> list[str]:
    """The words of a bullet that carry its meaning: no stop words, digits, single letters or
    Chinese function words."""
    stop = english_stopwords()
    return [
        t
        for t in tokenize(text)
        if t not in stop
        and t not in _CJK_FUNCTION_WORDS
        and not t.isdigit()
        and (len(t) > 1 or not t.isascii())
    ]


def _not_covered(bullet: str, statements: Sequence[StatementVerdict]) -> list[str]:
    """What of the bullet the statements leave out: a number or a technology none of them names
    (whole numbers and whole words: "30%" is not "3", "Google" is not "Go"), or too many of the
    bullet's content words (fewer than 70% are in the statements)."""
    joined = " ".join(s.statement for s in statements)
    stated = unicodedata.normalize("NFKC", joined).casefold()
    missed = []
    for quantity in quantities(bullet, []):
        written = unicodedata.normalize("NFKC", quantity.written).casefold()
        pattern = _NUMBER_BOUNDARY.format(re.escape(written))
        if not re.search(pattern, stated):
            missed.append(quantity.written)
    named = technologies_in(joined, lenient=True)
    for name in sorted(technologies_in(bullet) - named):
        missed.append(name)
    words = _content_words(bullet)
    if words:
        said = set(tokenize(joined))
        for name in named:  # "k8s" says what "Kubernetes" says
            said.update(t for spelling in spellings_of(name) for t in tokenize(spelling))
            said.update(tokenize(name))
        covered = sum(1 for w in words if w in said)
        if covered / len(words) < MIN_WORD_COVERAGE:
            left = [w for w in dict.fromkeys(words) if w not in said]
            missed.append(f"{len(words) - covered} of {len(words)} words ({', '.join(left[:6])})")
    return missed
