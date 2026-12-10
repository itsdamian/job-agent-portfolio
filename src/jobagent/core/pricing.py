"""What a language-model call costs, from its token counts.

Prices are USD per million tokens, copied from Anthropic's published pricing page
(https://platform.claude.com/docs/en/about-claude/pricing), checked on 2026-12-10. Prices
change: override one with ``JOBAGENT_PRICE_OVERRIDES`` rather than editing this file, and
re-check the table before a release.

Not modelled: prompt caching, the Batch API discount and US-only inference (1.1x). The app
uses none of them; if it starts to, the cost shown here is an upper bound for caching/batch
and too low for US-only inference.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

PER_MILLION = Decimal(1_000_000)
CENT_FRACTION = Decimal("0.000001")  # llm_call.cost_usd is NUMERIC(12, 6)
# Dearest real price is tens of dollars per million tokens; this only stops typos like 1e30,
# which would overflow the NUMERIC(12, 6) column.
MAX_PRICE = Decimal("100000")


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """USD per million tokens. ``long_*`` apply when the prompt is over ``long_after`` tokens
    (Claude Haiku 5.5 only; every request is priced on its own prompt length)."""

    input: Decimal
    output: Decimal
    long_after: int | None = None
    long_input: Decimal | None = None
    long_output: Decimal | None = None

    def __post_init__(self) -> None:
        for price in (self.input, self.output, self.long_input, self.long_output):
            if price is None:
                continue
            if not price.is_finite() or price < 0 or price > MAX_PRICE:
                raise ValueError(f"a price must be a number from 0 to {MAX_PRICE} per million")

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        if self.long_after is not None and input_tokens > self.long_after:
            rate_in = self.long_input if self.long_input is not None else self.input
            rate_out = self.long_output if self.long_output is not None else self.output
        else:
            rate_in, rate_out = self.input, self.output
        return (input_tokens * rate_in + output_tokens * rate_out) / PER_MILLION


def _p(input_: str, output: str) -> ModelPrice:
    return ModelPrice(Decimal(input_), Decimal(output))


# Checked 2026-12-10 against the pricing page above.
DEFAULT_PRICES: dict[str, ModelPrice] = {
    "claude-fable-5-2": _p("8", "40"),
    "claude-fable-5-1": _p("10", "50"),
    "claude-fable-5": _p("10", "50"),
    "claude-opus-5-5": _p("4", "20"),
    "claude-opus-5": _p("5", "25"),
    "claude-opus-4-8": _p("5", "25"),
    "claude-opus-4-7": _p("5", "25"),
    "claude-opus-4-6": _p("5", "25"),
    "claude-sonnet-5-5": _p("2", "10"),
    "claude-sonnet-5": _p("2", "10"),
    "claude-sonnet-4-6": _p("3", "15"),
    "claude-haiku-5-5": ModelPrice(
        Decimal("0.10"),
        Decimal("0.50"),
        long_after=100_000,
        long_input=Decimal("0.50"),
        long_output=Decimal("2.50"),
    ),
    "claude-haiku-4-5": _p("1", "5"),
}


class PriceOverrideError(ValueError):
    """A price override that cannot be used."""


class PriceTable:
    """Looks a model up and prices a call. A model without a price is charged at the dearest
    known price, so a budget never under-counts; ``is_known`` says whether that happened."""

    def __init__(self, prices: Mapping[str, ModelPrice] | None = None) -> None:
        self._prices = dict(DEFAULT_PRICES if prices is None else prices)
        if not self._prices:
            raise PriceOverrideError("the price table is empty")

    @classmethod
    def with_overrides(cls, overrides: Mapping[str, Mapping[str, object]] | None) -> "PriceTable":
        """``{"model-id": {"input": 3, "output": 15}}``, USD per million tokens. An override
        replaces the whole entry (including a long-prompt tier) for that model."""
        prices = dict(DEFAULT_PRICES)
        for model, entry in (overrides or {}).items():
            if not isinstance(entry, Mapping) or set(entry) != {"input", "output"}:
                raise PriceOverrideError(f"{model}: expected exactly the keys input and output")
            if any(isinstance(entry[key], bool) for key in ("input", "output")):
                raise PriceOverrideError(f"{model}: input and output must be numbers")
            try:
                prices[model] = ModelPrice(
                    Decimal(str(entry["input"])), Decimal(str(entry["output"]))
                )
            except (ArithmeticError, ValueError) as exc:
                raise PriceOverrideError(
                    f"{model}: input and output must be numbers from 0 to {MAX_PRICE}"
                ) from exc
        return cls(prices)

    def is_known(self, model: str) -> bool:
        return model in self._prices

    def price(self, model: str) -> ModelPrice:
        found = self._prices.get(model)
        if found is not None:
            return found
        return max(self._prices.values(), key=lambda p: (p.output, p.input))

    def cost(self, model: str, input_tokens: int, output_tokens: int) -> Decimal:
        """USD for one call, rounded to a millionth of a dollar."""
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("token counts cannot be negative")
        raw = self.price(model).cost(input_tokens, output_tokens)
        return raw.quantize(CENT_FRACTION, rounding=ROUND_HALF_UP)
