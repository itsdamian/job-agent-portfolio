"""First-pass screening of one posting (spec 4.1, plan D6).

Score, filters and matched items are computed by code (``core.screening``). The model only
words the one-line reason, from the facts and the matched items' tags; if its sentence fails
the checks (a technology that is not in those tags, an instruction, too long) or it cannot
be read, a template built from the facts replaces it. No retry: a template is as good here
and costs nothing. Without an API key for the model (a configuration error) the template is
used the same way, so scores and filters never depend on a key.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field

from jobagent.core.preference import JobPreference
from jobagent.core.screening import (
    MAX_REASON_CHARS,
    SCREEN_VERSION,
    PostingFacts,
    ScreenHit,
    check_reason,
    direction_score,
    final_score,
    hard_filter,
    reason_hits,
    relevance_score,
    template_reason,
)
from jobagent.llm.base import (
    DataBlock,
    Instruction,
    LLMConfigError,
    LLMMaxTokensError,
    LLMProvider,
    LLMRefusalError,
    LLMResponseError,
    LLMUsage,
)
from jobagent.llm.prompts import Prompt

PROMPT_NAME = "screen_reason"
SNIPPET_CHARS = 600
# The answer is one sentence (about 70 tokens). Haiku writes an adaptive "thinking" block first at
# the default effort, 450-600 tokens: with a 300 limit two of three real postings were cut off and
# fell back to the template. "low" effort skips it; the limit leaves room if it thinks anyway.
EFFORT = "low"
MAX_TOKENS = 800


class ScreenReason(BaseModel):
    reason: str = Field(max_length=MAX_REASON_CHARS * 4)


@dataclass(frozen=True, slots=True)
class ScreenOutcome:
    score: int
    relevance: int
    direction: int
    hard_filter_passed: bool
    hard_filter_reasons: tuple[str, ...]
    matched_item_ids: tuple[str, ...]
    reason: str
    reason_source: str  # "model" | "template"
    version: str
    usage: LLMUsage | None = None


def screen_posting(
    provider: LLMProvider,
    prompt: Prompt,
    preference: JobPreference,
    posting: PostingFacts,
    hits: Sequence[ScreenHit],
    *,
    model: str,
    relevance_weight: float,
    embedding_model: str | None = None,
) -> ScreenOutcome:
    """Score and explain one posting. Transport errors from the provider propagate; a model
    that refuses, is cut off or answers badly only costs the model's wording."""
    filtered = hard_filter(preference, posting)
    direction = direction_score(preference, posting)
    relevance, counted = relevance_score(hits, embedding_model)
    score = final_score(relevance, direction, relevance_weight)
    fallback = template_reason(
        counted,
        passed=filtered.passed,
        filter_reasons=filtered.reasons,
        direction=direction,
        posting=posting,
    )
    reason, source, usage = fallback, "template", None
    if filtered.passed and counted:
        asked = _ask(provider, prompt, posting, counted, direction, model=model)
        if asked is not None:
            reason, usage = asked
            source = "model"
    version = f"{SCREEN_VERSION}:{relevance_weight}" + (f":{prompt.git_hash[:12]}" if usage else "")
    return ScreenOutcome(
        score=score,
        relevance=relevance,
        direction=direction,
        hard_filter_passed=filtered.passed,
        hard_filter_reasons=filtered.reasons,
        matched_item_ids=tuple(h.id for h in counted),
        reason=reason,
        reason_source=source,
        version=version,
        usage=usage,
    )


def _ask(
    provider: LLMProvider,
    prompt: Prompt,
    posting: PostingFacts,
    counted: Sequence[ScreenHit],
    direction: int,
    *,
    model: str,
) -> tuple[str, LLMUsage] | None:
    facts = {
        "posting": {
            "title": posting.title,
            "company": posting.company,
            "location": posting.location,
            "snippet": (posting.snippet or "")[:SNIPPET_CHARS],
        },
        "matched_experience": [{"id": h.id, "tags": list(h.tags)} for h in reason_hits(counted)],
        "direction": "fits" if direction >= 67 else "differs" if direction < 34 else "unclear",
    }
    try:
        result = provider.structured(
            prompt.system,
            [
                Instruction("Write the one-line reason for the posting below."),
                DataBlock("posting", json.dumps(facts, ensure_ascii=False)),
            ],
            ScreenReason,
            model=model,
            effort=EFFORT,
            max_tokens=MAX_TOKENS,
        )
    except (LLMResponseError, LLMRefusalError, LLMMaxTokensError, LLMConfigError):
        return None  # no usable model answer, or no key at all: the template stands in
    reason = " ".join(result.output.reason.split())
    if check_reason(reason, counted):
        return None
    return reason, result.usage
