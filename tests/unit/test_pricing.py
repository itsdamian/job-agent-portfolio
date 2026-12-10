from decimal import Decimal

import pytest

from jobagent.core.pricing import DEFAULT_PRICES, ModelPrice, PriceOverrideError, PriceTable

TABLE = PriceTable()


def usd(value: str) -> Decimal:
    return Decimal(value)


# Hand-worked: tokens / 1,000,000 * price per million.
@pytest.mark.parametrize(
    ("model", "tokens_in", "tokens_out", "expected"),
    [
        ("claude-sonnet-5-5", 1_000_000, 0, "2.000000"),
        ("claude-sonnet-5-5", 0, 1_000_000, "10.000000"),
        ("claude-sonnet-5-5", 12_345, 6_789, "0.092580"),  # 0.02469 + 0.06789
        ("claude-opus-5-5", 20_000, 5_000, "0.180000"),  # 0.08 + 0.10
        ("claude-haiku-5-5", 100_000, 10_000, "0.015000"),  # at the threshold: short tier
        ("claude-haiku-5-5", 100_001, 10_000, "0.075001"),  # over it: 0.0500005 + 0.025
        ("claude-sonnet-5-5", 0, 0, "0.000000"),
    ],
)
def test_cost_is_tokens_times_the_published_price(model, tokens_in, tokens_out, expected):
    assert TABLE.cost(model, tokens_in, tokens_out) == usd(expected)


def test_haiku_long_prompt_prices_the_whole_request_at_the_higher_rates():
    short = TABLE.cost("claude-haiku-5-5", 100_000, 1_000_000)
    long = TABLE.cost("claude-haiku-5-5", 100_001, 1_000_000)

    assert short == usd("0.510000")  # 0.01 + 0.5
    assert long == usd("2.550001")  # 0.0500005 rounded + 2.5


def test_cost_rounds_half_up_to_a_millionth_of_a_dollar():
    # 5 input tokens at $2/MTok is 0.00001 exactly; 1 token is 0.000002.
    assert TABLE.cost("claude-sonnet-5-5", 1, 0) == usd("0.000002")
    # 1 token at $0.10/MTok = 0.0000001 -> rounds to 0.000000.
    assert TABLE.cost("claude-haiku-5-5", 1, 0) == usd("0.000000")
    # 5 tokens at $0.10/MTok = 0.0000005 -> half up -> 0.000001.
    assert TABLE.cost("claude-haiku-5-5", 5, 0) == usd("0.000001")


def test_an_unknown_model_is_charged_at_the_dearest_known_price_so_a_budget_never_undercounts():
    dearest = max(DEFAULT_PRICES.values(), key=lambda p: (p.output, p.input))

    assert not TABLE.is_known("some-new-model")
    assert TABLE.is_known("claude-sonnet-5-5")
    assert TABLE.price("some-new-model") == dearest
    assert TABLE.cost("some-new-model", 1_000_000, 0) == dearest.input.quantize(Decimal("0.000001"))


def test_negative_token_counts_are_refused():
    with pytest.raises(ValueError, match="negative"):
        TABLE.cost("claude-sonnet-5-5", -1, 0)


def test_overrides_replace_a_models_price_and_leave_the_rest():
    table = PriceTable.with_overrides({"claude-sonnet-5-5": {"input": 3, "output": 15}})

    assert table.cost("claude-sonnet-5-5", 1_000_000, 1_000_000) == usd("18.000000")
    assert table.cost("claude-opus-5-5", 1_000_000, 0) == usd("4.000000")


def test_an_override_can_price_a_model_the_table_does_not_know():
    table = PriceTable.with_overrides({"gpt-x": {"input": 1.25, "output": 10}})

    assert table.is_known("gpt-x")
    assert table.cost("gpt-x", 1_000_000, 1_000_000) == usd("11.250000")


def test_overriding_haiku_drops_its_long_prompt_tier():
    table = PriceTable.with_overrides({"claude-haiku-5-5": {"input": 1, "output": 2}})

    assert table.cost("claude-haiku-5-5", 500_000, 0) == usd("0.500000")


@pytest.mark.parametrize(
    "bad",
    [
        {"m": {"input": 1}},
        {"m": {"input": 1, "output": 2, "extra": 3}},
        {"m": {"input": -1, "output": 2}},
        {"m": {"input": "abc", "output": 2}},
        {"m": 5},
    ],
)
def test_bad_overrides_are_refused(bad):
    with pytest.raises(PriceOverrideError):
        PriceTable.with_overrides(bad)


def test_every_default_price_is_positive_and_haiku_is_the_only_tiered_one():
    assert all(p.input > 0 and p.output > 0 for p in DEFAULT_PRICES.values())
    tiered = {m for m, p in DEFAULT_PRICES.items() if p.long_after is not None}
    assert tiered == {"claude-haiku-5-5"}


def test_a_price_cannot_be_negative():
    with pytest.raises(ValueError):
        ModelPrice(Decimal("-1"), Decimal("1"))


@pytest.mark.parametrize(
    "bad",
    [
        {"m": {"input": "Infinity", "output": 1}},
        {"m": {"input": 1, "output": "NaN"}},
        {"m": {"input": 1e30, "output": 1}},
        {"m": {"input": 100001, "output": 1}},
        {"m": {"input": True, "output": 1}},
        {"m": {"input": 1, "output": False}},
    ],
)
def test_overrides_that_would_overflow_or_are_not_numbers_are_refused(bad):
    with pytest.raises(PriceOverrideError):
        PriceTable.with_overrides(bad)


def test_the_highest_allowed_price_still_prices_a_large_call_inside_the_column():
    table = PriceTable.with_overrides({"m": {"input": 100000, "output": 100000}})

    assert table.cost("m", 1_000_000, 1_000_000) == Decimal("200000.000000")  # fits NUMERIC(12, 6)
