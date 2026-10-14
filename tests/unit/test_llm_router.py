import pytest
from pydantic import BaseModel

from jobagent.llm import (
    FakeProvider,
    Instruction,
    LLMConfigError,
    RoutingProvider,
    build_provider,
)
from jobagent.settings import LLMSettings


class Out(BaseModel):
    who: str


def backend(name: str) -> FakeProvider:
    fake = FakeProvider()
    fake.register(Out(who=name))
    return fake


def ask(router: RoutingProvider, model: str):
    return router.structured("sys", [Instruction("hi")], Out, model=model, max_tokens=10)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-opus-5-5", "anthropic"),
        ("claude-haiku-5-5", "anthropic"),
        ("gpt-5", "openai"),
        ("gpt-4.1-mini", "openai"),
        ("o3", "openai"),
        ("o4-mini", "openai"),
    ],
)
def test_routes_by_model_family(model, expected):
    router = RoutingProvider(lambda: backend("anthropic"), lambda: backend("openai"))

    assert ask(router, model).output.who == expected


@pytest.mark.parametrize("model", ["gemini-3", "llama-4", "opus", "ocean", "claude", ""])
def test_unknown_model_family_is_a_config_error(model):
    router = RoutingProvider(lambda: backend("anthropic"), lambda: backend("openai"))

    with pytest.raises(LLMConfigError, match="which provider"):
        ask(router, model)


def test_backends_are_built_lazily_and_once():
    built = []

    def make_anthropic():
        built.append("anthropic")
        return backend("anthropic")

    def make_openai():
        built.append("openai")
        return backend("openai")

    router = RoutingProvider(make_anthropic, make_openai)
    assert built == []

    ask(router, "claude-opus-5-5")
    ask(router, "claude-opus-5-5")

    assert built == ["anthropic"]  # no OpenAI backend (and no OpenAI key) needed


def test_missing_key_names_the_variable_only_when_that_vendor_is_used():
    router = build_provider(LLMSettings(anthropic_api_key=None, openai_api_key=None))

    with pytest.raises(LLMConfigError, match="^ANTHROPIC_API_KEY is not set$"):
        ask(router, "claude-opus-5-5")
    with pytest.raises(LLMConfigError, match="^OPENAI_API_KEY is not set$"):
        ask(router, "gpt-5")
