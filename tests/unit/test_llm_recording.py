"""RecordingProvider: every call is written down when it ends, whatever happened."""

from decimal import Decimal

import pytest
from pydantic import BaseModel

from jobagent.core.pricing import PriceTable
from jobagent.llm import (
    FakeProvider,
    Instruction,
    LLMConnectionError,
    LLMMaxTokensError,
    LLMResponseError,
    LLMUsage,
)
from jobagent.llm.recording import CallRecord, RecordingProvider, for_posting, prompt_label

MODEL = "claude-sonnet-5-5"


class Answer(BaseModel):
    text: str


def make(fake: FakeProvider, **kwargs):
    records: list[CallRecord] = []
    provider = RecordingProvider(fake, records.append, **kwargs)
    return provider, records


def call(provider, system="You answer.", model=MODEL):
    return provider.structured(
        system, [Instruction("Say hi.")], Answer, model=model, effort="low", max_tokens=100
    )


def test_a_successful_call_is_recorded_with_tokens_cost_and_call_site():
    fake = FakeProvider()
    fake.register(Answer(text="hi"))
    provider, records = make(fake)

    result = call(provider)

    assert result.output == Answer(text="hi")
    (record,) = records
    assert record.purpose == "Answer" and record.status == "ok"
    assert record.model == MODEL and record.posting_id is None
    assert (record.input_tokens, record.output_tokens) == (
        result.usage.input_tokens,
        result.usage.output_tokens,
    )
    expected = PriceTable().cost(MODEL, result.usage.input_tokens, result.usage.output_tokens)
    assert record.cost_usd == expected
    assert record.prompt_label == prompt_label("You answer.")


def test_the_prompt_label_changes_with_the_prompt():
    assert prompt_label("a") != prompt_label("b")
    assert prompt_label("a") == prompt_label("a")
    assert len(prompt_label("a")) == 12


def test_the_posting_comes_from_the_surrounding_block_and_resets_after_it():
    fake = FakeProvider()
    fake.register(Answer(text="hi"))
    provider, records = make(fake)

    with for_posting(42):
        call(provider)
        with for_posting(7):
            call(provider)
        call(provider)
    call(provider)

    assert [r.posting_id for r in records] == [42, 7, 42, None]


def test_a_billed_but_unusable_answer_is_recorded_as_failed_with_its_cost():
    spent = LLMUsage(input_tokens=1000, output_tokens=64, model=MODEL, stop_reason="max_tokens")
    fake = FakeProvider()
    fake.register(LLMMaxTokensError(MODEL, 64).with_usage(spent), schema=Answer)
    provider, records = make(fake)

    with pytest.raises(LLMMaxTokensError):
        call(provider)

    (record,) = records
    assert record.status == "failed"
    assert (record.input_tokens, record.output_tokens) == (1000, 64)
    assert record.cost_usd == PriceTable().cost(MODEL, 1000, 64) > 0


def test_a_call_that_never_reached_the_api_is_recorded_as_failed_and_free():
    fake = FakeProvider()
    fake.register(LLMConnectionError("down"), schema=Answer)
    provider, records = make(fake)

    with pytest.raises(LLMConnectionError):
        call(provider)

    (record,) = records
    assert record.status == "failed" and record.cost_usd == Decimal("0")
    assert (record.input_tokens, record.output_tokens) == (0, 0)
    assert record.model == MODEL  # the requested one: nothing answered


def test_a_failed_first_attempt_is_not_lost_when_the_retry_also_fails_or_succeeds():
    """The reason for recording at the end of every call, not at the end of the flow."""
    first = LLMUsage(input_tokens=500, output_tokens=30, model=MODEL, stop_reason="end_turn")
    fake = FakeProvider()
    fake.register(LLMResponseError("bad shape").with_usage(first), schema=Answer, times=1)
    fake.register(Answer(text="fixed"))
    provider, records = make(fake)

    with pytest.raises(LLMResponseError):
        call(provider)
    call(provider)  # the retry

    assert [r.status for r in records] == ["failed", "ok"]
    assert records[0].input_tokens == 500


def test_the_model_that_answered_is_recorded_not_the_one_requested():
    class Fallback(FakeProvider):
        def structured(self, *a, **k):
            result = super().structured(*a, **k)
            return type(result)(
                output=result.output,
                usage=LLMUsage(10, 5, "claude-opus-4-8", "end_turn", fallback_used=True),
            )

    fake = Fallback()
    fake.register(Answer(text="hi"))
    provider, records = make(fake)

    call(provider)

    assert records[0].model == "claude-opus-4-8"
    assert records[0].cost_usd == PriceTable().cost("claude-opus-4-8", 10, 5)


def test_a_sink_that_fails_never_takes_the_answer_away(caplog):
    fake = FakeProvider()
    fake.register(Answer(text="paid for"))

    def broken(record: CallRecord) -> None:
        raise RuntimeError("database is down")

    provider = RecordingProvider(fake, broken)

    with caplog.at_level("ERROR"):
        result = call(provider)

    assert result.output == Answer(text="paid for")
    assert "could not record an LLM call" in caplog.text


def test_prices_can_be_overridden():
    fake = FakeProvider()
    fake.register(Answer(text="hi"))
    table = PriceTable.with_overrides({MODEL: {"input": 1000, "output": 1000}})
    provider, records = make(fake, prices=table)

    result = call(provider)

    total = result.usage.input_tokens + result.usage.output_tokens
    assert records[0].cost_usd == (Decimal(total) * 1000 / 1_000_000).quantize(Decimal("0.000001"))


def test_other_errors_are_recorded_and_still_raised():
    fake = FakeProvider()
    fake.register(ValueError("a bug, not an LLM error"), schema=Answer)
    provider, records = make(fake)

    with pytest.raises(ValueError):
        call(provider)

    assert records[0].status == "failed" and records[0].cost_usd == Decimal("0")


def test_build_runtime_wraps_the_provider_in_key_watching_around_recording():
    """Wiring check: calls are recorded, and what they find out about the keys reaches the
    KeyHealth the API reads."""
    from jobagent.services.capabilities import KeyWatchingProvider
    from jobagent.services.runtime import build_runtime
    from jobagent.settings import LLMSettings, Settings

    runtime = build_runtime(
        Settings(database_url="postgresql+psycopg://u:p@localhost/none"), LLMSettings()
    )
    try:
        assert isinstance(runtime.provider, KeyWatchingProvider)
        assert isinstance(runtime.provider._inner, RecordingProvider)
        assert runtime.provider._health is runtime.key_health
    finally:
        runtime.engine.dispose()


def test_a_price_that_cannot_be_computed_never_takes_the_answer_away(caplog):
    class Broken(PriceTable):
        def cost(self, model, input_tokens, output_tokens):
            raise ArithmeticError("overflow")

    fake = FakeProvider()
    fake.register(Answer(text="paid for"))
    provider, records = make(fake, prices=Broken())

    with caplog.at_level("ERROR"):
        result = call(provider)

    assert result.output == Answer(text="paid for")
    assert records[0].cost_usd == Decimal("0") and records[0].status == "ok"
    assert "could not price" in caplog.text


def test_a_failed_call_still_raises_its_own_error_when_pricing_is_broken():
    class Broken(PriceTable):
        def cost(self, model, input_tokens, output_tokens):
            raise ArithmeticError("overflow")

    spent = LLMUsage(input_tokens=10, output_tokens=5, model=MODEL, stop_reason="max_tokens")
    fake = FakeProvider()
    fake.register(LLMMaxTokensError(MODEL, 5).with_usage(spent), schema=Answer)
    provider, _ = make(fake, prices=Broken())

    with pytest.raises(LLMMaxTokensError):  # not ArithmeticError
        call(provider)


def test_a_declined_fallback_attempt_gets_its_own_failed_row_at_its_own_price():
    from jobagent.llm.base import DeclinedHop

    class Fallback(FakeProvider):
        def structured(self, *a, **k):
            result = super().structured(*a, **k)
            usage = LLMUsage(
                10, 5, "claude-sonnet-5-5", "end_turn", True,
                declined=(DeclinedHop("claude-opus-5-5", 1000, 100),),
            )  # fmt: skip
            return type(result)(output=result.output, usage=usage)

    fake = Fallback()
    fake.register(Answer(text="hi"))
    provider, records = make(fake)

    with for_posting(9):
        call(provider)

    assert [(r.model, r.status) for r in records] == [
        ("claude-sonnet-5-5", "ok"),
        ("claude-opus-5-5", "failed"),
    ]
    assert records[1].cost_usd == PriceTable().cost("claude-opus-5-5", 1000, 100)
    assert (records[1].input_tokens, records[1].output_tokens) == (1000, 100)
    assert {r.posting_id for r in records} == {9} and records[0].prompt_label == records[
        1
    ].prompt_label
