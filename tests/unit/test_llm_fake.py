import pytest
from pydantic import BaseModel

from jobagent.llm import (
    DataBlock,
    FakeProvider,
    Instruction,
    LLMRefusalError,
    UnregisteredCallError,
)


class Reqs(BaseModel):
    items: list[str]


class Reason(BaseModel):
    text: str


def ask(fake: FakeProvider, text: str = "hello", schema=Reqs, **kwargs):
    return fake.structured(
        "system", [Instruction(text)], schema, model="m", max_tokens=100, **kwargs
    )


def test_returns_the_registered_object_and_records_the_call():
    fake = FakeProvider()
    answer = Reqs(items=["Kafka"])
    fake.register(answer)

    result = fake.structured(
        "sys prompt",
        [Instruction("task"), DataBlock("jd", "body")],
        Reqs,
        model="claude-opus-5-5",
        effort="low",
        max_tokens=77,
    )

    assert result.output is answer
    assert result.usage.stop_reason == "end_turn"
    assert result.usage.model == "claude-opus-5-5"
    (call,) = fake.calls
    assert call.system == "sys prompt"
    assert call.schema is Reqs
    assert call.model == "claude-opus-5-5"
    assert call.effort == "low"
    assert call.max_tokens == 77
    assert call.user_text == 'task\n\n<untrusted_data label="jd">\nbody\n</untrusted_data>'


def test_unregistered_input_fails_loudly_without_echoing_the_input():
    fake = FakeProvider()
    fake.register(Reqs(items=["a"]), contains="registered-marker")

    with pytest.raises(UnregisteredCallError) as caught:
        ask(fake, "SECRET-INPUT never registered")

    assert "Reqs" in str(caught.value)
    assert "registered-marker" in str(caught.value)
    assert "SECRET-INPUT" not in str(caught.value)
    assert len(fake.calls) == 1  # the failed call is still recorded


def test_no_registrations_at_all_fails():
    with pytest.raises(UnregisteredCallError):
        ask(FakeProvider())


def test_matching_is_by_schema():
    fake = FakeProvider()
    fake.register(Reqs(items=["a"]))

    with pytest.raises(UnregisteredCallError):
        ask(fake, schema=Reason)


def test_matching_by_substring_picks_the_right_answer():
    fake = FakeProvider()
    fake.register(Reqs(items=["kafka"]), contains="Kafka job")
    fake.register(Reqs(items=["react"]), contains="React job")

    assert ask(fake, "React job posting").output.items == ["react"]
    assert ask(fake, "Kafka job posting").output.items == ["kafka"]


def test_times_scripts_fail_once_then_work():
    fake = FakeProvider()
    fake.register(Reqs(items=["bad"]), times=1)
    fake.register(Reqs(items=["good"]))

    assert ask(fake).output.items == ["bad"]
    assert ask(fake).output.items == ["good"]
    assert ask(fake).output.items == ["good"]


def test_exhausted_registration_without_fallback_fails():
    fake = FakeProvider()
    fake.register(Reqs(items=["once"]), times=1)
    ask(fake)

    with pytest.raises(UnregisteredCallError):
        ask(fake)


def test_registered_exceptions_are_raised():
    fake = FakeProvider()
    fake.register(LLMRefusalError("m", "cyber"), schema=Reqs, times=1)
    fake.register(Reqs(items=["ok"]))

    with pytest.raises(LLMRefusalError):
        ask(fake)
    assert ask(fake).output.items == ["ok"]


def test_exception_needs_a_schema():
    with pytest.raises(ValueError, match="schema is required"):
        FakeProvider().register(RuntimeError("x"))


def test_times_must_be_positive():
    with pytest.raises(ValueError, match="times"):
        FakeProvider().register(Reqs(items=[]), times=0)


def test_invalid_requests_are_rejected_like_the_real_providers():
    fake = FakeProvider()
    fake.register(Reqs(items=[]))

    with pytest.raises(ValueError, match="user_blocks is empty"):
        fake.structured("sys", [], Reqs, model="m", max_tokens=1)
    assert fake.calls == []
