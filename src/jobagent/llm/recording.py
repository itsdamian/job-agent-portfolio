"""Writes down what every language-model call cost (spec R10.10, plan F2).

``RecordingProvider`` wraps any provider. Each call is recorded when it ENDS, success or
failure, so a retry that fails later cannot take the first attempt's cost with it. Where the
record goes is the caller's business (a ``sink`` function): this package may not depend on
storage. A sink that raises never breaks the model call; the failure is logged instead.

The call site is identified by the answer schema's name (``JDRequirements``, ``Judgements``,
...), which is stable and needs no change at the many call sites. The posting a call belongs
to is taken from ``for_posting``.
"""

import hashlib
import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from decimal import Decimal

from pydantic import BaseModel

from jobagent.core.pricing import PriceTable
from jobagent.llm.base import Effort, LLMProvider, LLMUsage, StructuredResult, UserBlock

log = logging.getLogger(__name__)

_posting_id: ContextVar[int | None] = ContextVar("llm_recording_posting_id", default=None)


@contextmanager
def for_posting(posting_id: int | None) -> Iterator[None]:
    """Calls made inside the block are recorded against this posting."""
    token = _posting_id.set(posting_id)
    try:
        yield
    finally:
        _posting_id.reset(token)


@dataclass(frozen=True, slots=True)
class CallRecord:
    purpose: str  # the answer schema's name
    model: str  # the model that answered (after a fallback), else the one requested
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    status: str  # "ok" | "failed"
    posting_id: int | None
    prompt_label: str  # short hash of the system prompt: changes when the prompt does


Sink = Callable[[CallRecord], None]


def prompt_label(system: str) -> str:
    return hashlib.sha256(system.encode("utf-8")).hexdigest()[:12]


class RecordingProvider(LLMProvider):
    def __init__(self, inner: LLMProvider, sink: Sink, prices: PriceTable | None = None) -> None:
        self._inner = inner
        self._sink = sink
        self._prices = prices or PriceTable()

    def structured[T: BaseModel](
        self,
        system: str,
        user_blocks: Sequence[UserBlock],
        schema: type[T],
        *,
        model: str,
        effort: Effort | None = None,
        max_tokens: int,
    ) -> StructuredResult[T]:
        label = prompt_label(system)
        try:
            result = self._inner.structured(
                system,
                user_blocks,
                schema,
                model=model,
                effort=effort,
                max_tokens=max_tokens,
            )
        except Exception as exc:
            # A billed-but-unusable answer carries its usage; nothing was billed otherwise.
            self._record(schema, model, getattr(exc, "usage", None), "failed", label)
            raise
        self._record(schema, model, result.usage, "ok", label)
        return result

    def _record(
        self,
        schema: type[BaseModel],
        requested_model: str,
        usage: LLMUsage | None,
        status: str,
        label: str,
    ) -> None:
        model = usage.model if usage else requested_model
        tokens_in = usage.input_tokens if usage else 0
        tokens_out = usage.output_tokens if usage else 0
        cost = Decimal("0")
        if usage:
            try:
                cost = self._prices.cost(model, tokens_in, tokens_out)
            except Exception:  # a bad price table must not take a paid-for answer away
                log.error("could not price an LLM call (%s); recorded as 0", model)
        record = CallRecord(
            purpose=schema.__name__,
            model=model,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            cost_usd=cost,
            status=status,
            posting_id=_posting_id.get(),
            prompt_label=label,
        )
        self._write(record)
        # Attempts a refusal fallback gave up on: one failed row each, priced at its own model.
        for hop in usage.declined if usage else ():
            hop_cost = Decimal("0")
            try:
                hop_cost = self._prices.cost(hop.model, hop.input_tokens, hop.output_tokens)
            except Exception:
                log.error("could not price a declined attempt (%s); recorded as 0", hop.model)
            self._write(
                replace(
                    record,
                    model=hop.model,
                    input_tokens=hop.input_tokens,
                    output_tokens=hop.output_tokens,
                    cost_usd=hop_cost,
                    status="failed",
                )
            )

    def _write(self, record: CallRecord) -> None:
        try:
            self._sink(record)
        except Exception:
            # Never let bookkeeping take a paid-for answer away. Loud, because the budget
            # would now be short by this call.
            log.error("could not record an LLM call (%s, %s)", record.purpose, record.model)
