"""Which features work, per combination of key, embedder and Gmail state."""

import json

import httpx
import pytest
from pydantic import BaseModel

from jobagent.llm import FakeProvider, Instruction, LLMRequestError, LLMServerError
from jobagent.services import capabilities as cap
from jobagent.services.capabilities import (
    ANTHROPIC_KEY,
    EMBEDDER_URL,
    GMAIL_TOKEN,
    compute_capabilities,
    key_variable,
)
from jobagent.settings import GmailSettings, LLMSettings, Settings

KEY = "sk-ant-not-a-real-key-0123456789"


def llm(**kwargs) -> LLMSettings:
    return LLMSettings(**kwargs)


def with_key(**kwargs) -> LLMSettings:
    return llm(anthropic_api_key=KEY, **kwargs)


def status(caps, feature_id: str) -> str:
    return caps.get(feature_id).status


def test_everything_works_with_a_key_an_embedder_and_a_token():
    caps = compute_capabilities(with_key(), embedder="ok", gmail="ok")

    assert caps.all_available and caps.llm_enabled


def test_without_any_key_the_llm_features_are_off_and_screening_falls_back_to_a_template():
    caps = compute_capabilities(llm(), embedder="ok", gmail="ok")

    assert not caps.llm_enabled
    assert status(caps, "screening_reason") == "degraded"
    assert caps.get("screening_reason").missing == (ANTHROPIC_KEY,)
    assert "template" in caps.get("screening_reason").detail
    for feature in ("jd_parse", "fit_assessment", "resume_generation", "claim_judge"):
        assert status(caps, feature) == "unavailable"
        assert ANTHROPIC_KEY in caps.get(feature).missing
    # what needs no model keeps working
    assert status(caps, "retrieval") == "available"
    assert status(caps, "alert_import") == "available"


def test_a_rejected_key_turns_the_same_features_off_and_says_why():
    caps = compute_capabilities(
        with_key(), embedder="ok", gmail="ok", rejected_keys=frozenset({ANTHROPIC_KEY})
    )

    assert not caps.llm_enabled
    assert "rejected" in caps.get("jd_parse").detail
    assert status(caps, "screening_reason") == "degraded"


def test_an_unreachable_embedder_stops_what_needs_search_but_not_parsing():
    caps = compute_capabilities(with_key(), embedder="unreachable", gmail="ok")

    assert status(caps, "jd_parse") == "available"
    for feature in ("retrieval", "fit_assessment", "resume_generation"):
        assert status(caps, feature) == "unavailable"
        assert "embedder" in caps.get(feature).detail
    assert status(caps, "screening_reason") == "available"


def test_an_unset_embedder_url_is_named_as_the_missing_variable():
    caps = compute_capabilities(with_key(), embedder="not_configured", gmail="ok")

    assert caps.get("retrieval").missing == (EMBEDDER_URL,)
    assert caps.get("fit_assessment").missing == (EMBEDDER_URL,)


def test_an_embedder_that_answers_but_is_not_ready_is_unavailable():
    caps = compute_capabilities(with_key(), embedder="invalid", gmail="ok")

    assert status(caps, "retrieval") == "unavailable"
    assert "not ready" in caps.get("retrieval").detail


@pytest.mark.parametrize(
    ("probe", "words"), [("not_configured", "gmail auth"), ("invalid", "unusable")]
)
def test_a_missing_or_bad_gmail_token_only_stops_the_import(probe, words):
    caps = compute_capabilities(with_key(), embedder="ok", gmail=probe)

    assert status(caps, "alert_import") == "unavailable"
    assert words in caps.get("alert_import").detail
    assert all(status(caps, f) == "available" for f in ("jd_parse", "retrieval", "claim_judge"))


def test_a_missing_gmail_token_names_its_variable():
    caps = compute_capabilities(with_key(), embedder="ok", gmail="not_configured")

    assert caps.get("alert_import").missing == (GMAIL_TOKEN,)


def test_the_judge_needs_a_key_for_its_own_vendor():
    # Main and small models are Claude (key set); the judge is an OpenAI model without a key.
    caps = compute_capabilities(with_key(judge_model="gpt-5"), embedder="ok", gmail="ok")

    assert status(caps, "claim_judge") == "unavailable"
    assert caps.get("claim_judge").missing == ("OPENAI_API_KEY",)
    assert status(caps, "resume_generation") == "unavailable"
    assert status(caps, "fit_assessment") == "available"


def test_a_judge_equal_to_the_generating_model_is_a_config_problem_not_a_crash():
    caps = compute_capabilities(
        with_key(main_model="claude-sonnet-5-5", judge_model="claude-sonnet-5-5"),
        embedder="ok",
        gmail="ok",
    )

    assert status(caps, "claim_judge") == "unavailable"
    assert "must differ" in caps.get("claim_judge").detail
    assert caps.get("claim_judge").missing == ("JOBAGENT_JUDGE_MODEL",)


def test_openai_main_model_is_judged_by_the_openai_key():
    caps = compute_capabilities(
        with_key(main_model="gpt-5", small_model="claude-haiku-5-5"), embedder="ok", gmail="ok"
    )

    assert status(caps, "jd_parse") == "unavailable"
    assert caps.get("jd_parse").missing == ("OPENAI_API_KEY",)
    assert key_variable("gpt-5") == "OPENAI_API_KEY" and key_variable("claude-x") == ANTHROPIC_KEY


def test_no_detail_echoes_a_key_value():
    caps = compute_capabilities(
        with_key(), embedder="ok", gmail="ok", rejected_keys=frozenset({ANTHROPIC_KEY})
    )

    assert KEY not in repr(caps)


# --- probes ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected"),
    [(200, "ok"), (503, "invalid"), (500, "invalid"), (httpx.ConnectError("down"), "unreachable")],
)
def test_the_embedder_probe(monkeypatch, answer, expected):
    seen = []

    def fake_get(url, timeout):
        seen.append(url)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    monkeypatch.setattr(cap.httpx, "get", fake_get)
    settings = Settings(database_url="postgresql://x/y", embedder_url="http://embedder:8000/")

    assert cap.probe_embedder(settings) == expected
    assert seen == ["http://embedder:8000/healthz"]


def test_the_embedder_probe_needs_a_url():
    assert cap.probe_embedder(Settings(database_url="postgresql://x/y")) == "not_configured"


def test_the_gmail_probe_reads_the_env_token_or_the_file(tmp_path):
    good = json.dumps(
        {
            "refresh_token": "r",
            "client_id": "c",
            "client_secret": "s",
            "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
        }
    )

    assert cap.probe_gmail(GmailSettings(data_dir=tmp_path)) == "not_configured"
    assert cap.probe_gmail(GmailSettings(data_dir=tmp_path, gmail_token_json=good)) == "ok"
    assert (
        cap.probe_gmail(GmailSettings(data_dir=tmp_path, gmail_token_json="not json")) == "invalid"
    )

    (tmp_path / "gmail_token.json").write_text(good)
    assert cap.probe_gmail(GmailSettings(data_dir=tmp_path)) == "ok"
    (tmp_path / "gmail_token.json").write_text("garbage")
    assert cap.probe_gmail(GmailSettings(data_dir=tmp_path)) == "invalid"


# --- the online key check ----------------------------------------------------------------------


def test_check_keys_online_asks_only_about_keys_that_are_set_and_used(monkeypatch):
    asked = []

    def fake(api_key, model, **kwargs):
        asked.append((api_key, model))
        return "rejected"

    monkeypatch.setattr(cap, "check_anthropic_key", fake)
    monkeypatch.setattr(cap, "check_openai_key", lambda *a, **k: asked.append("openai") or "ok")

    results = cap.check_keys_online(with_key())

    assert results == {"ANTHROPIC_API_KEY": "rejected"}
    assert asked == [(KEY, with_key().main_model)]  # one cheap lookup, with the main model
    assert cap.rejected_keys(results) == frozenset({"ANTHROPIC_API_KEY"})
    assert cap.check_keys_online(llm()) == {}


# --- what real calls teach us about the keys ---------------------------------------------------


class KeyAnswer(BaseModel):
    x: str


def _watching(inner):
    from jobagent.services.capabilities import KeyHealth, KeyWatchingProvider

    health = KeyHealth()
    return KeyWatchingProvider(inner, health), health


def _ask(provider, model="claude-opus-5-5"):
    return provider.structured("s", [Instruction("i")], KeyAnswer, model=model, max_tokens=10)


def test_a_401_from_a_real_call_marks_the_key_rejected_and_the_error_passes_through():
    fake = FakeProvider()
    fake.register(LLMRequestError("Anthropic", 401, "authentication_error"), schema=KeyAnswer)
    provider, health = _watching(fake)

    with pytest.raises(LLMRequestError):
        _ask(provider)

    assert health.rejected() == frozenset({"ANTHROPIC_API_KEY"})


def test_other_errors_do_not_blame_the_key_and_a_working_call_clears_the_blame():
    fake = FakeProvider()
    fake.register(LLMServerError("Anthropic", 500), schema=KeyAnswer, times=1)
    fake.register(
        LLMRequestError("Anthropic", 400, "invalid_request_error"), schema=KeyAnswer, times=1
    )
    fake.register(KeyAnswer(x="fine"))
    provider, health = _watching(fake)

    with pytest.raises(LLMServerError):
        _ask(provider)
    with pytest.raises(LLMRequestError):
        _ask(provider)
    assert health.rejected() == frozenset()

    health.mark("ANTHROPIC_API_KEY", "rejected")
    _ask(provider)
    assert health.rejected() == frozenset() and health.status["ANTHROPIC_API_KEY"] == "ok"


def test_the_vendor_is_taken_from_the_model_name():
    fake = FakeProvider()
    fake.register(LLMRequestError("OpenAI", 401, "invalid_api_key"), schema=KeyAnswer)
    provider, health = _watching(fake)

    with pytest.raises(LLMRequestError):
        _ask(provider, model="gpt-5")

    assert health.rejected() == frozenset({"OPENAI_API_KEY"})


# --- statuses: what counts as a rejected key ---------------------------------------------------


def test_a_403_is_not_a_rejected_key_so_the_features_stay_on():
    fake = FakeProvider()
    fake.register(LLMRequestError("Anthropic", 403, "permission_error"), schema=KeyAnswer)
    provider, health = _watching(fake)

    with pytest.raises(LLMRequestError):
        _ask(provider)

    assert health.rejected() == frozenset()


def _health_with_online_results(monkeypatch, results):
    from datetime import UTC, datetime

    from jobagent.services.capabilities import KeyHealth

    monkeypatch.setattr(cap, "check_keys_online", lambda llm, **k: results)
    health = KeyHealth()
    return health, lambda: health.refresh(with_key(), datetime.now(UTC), force=True)


@pytest.mark.parametrize("later", ["unreachable", "rate_limited", "forbidden", "unknown_model"])
def test_an_online_check_that_learns_nothing_does_not_clear_a_real_rejection(monkeypatch, later):
    health, refresh = _health_with_online_results(monkeypatch, {"ANTHROPIC_API_KEY": later})
    health.mark("ANTHROPIC_API_KEY", "rejected")

    refresh()

    assert health.rejected() == frozenset({"ANTHROPIC_API_KEY"})


def test_an_online_check_that_finds_the_key_working_clears_the_rejection(monkeypatch):
    health, refresh = _health_with_online_results(monkeypatch, {"ANTHROPIC_API_KEY": "ok"})
    health.mark("ANTHROPIC_API_KEY", "rejected")

    refresh()

    assert health.rejected() == frozenset() and health.status == {"ANTHROPIC_API_KEY": "ok"}


def test_a_key_that_is_no_longer_set_disappears_from_the_status(monkeypatch):
    health, refresh = _health_with_online_results(monkeypatch, {})
    health.mark("OPENAI_API_KEY", "ok")

    refresh()

    assert health.status == {}


def test_the_same_reason_is_not_repeated_when_main_model_and_judge_lack_one_key():
    caps = compute_capabilities(llm(), embedder="ok", gmail="ok")

    assert caps.get("resume_generation").detail.count("ANTHROPIC_API_KEY is not set") == 1
