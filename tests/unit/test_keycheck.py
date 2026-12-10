"""The free key check: real SDKs, scripted HTTP, no tokens spent."""

from llm_http import FAKE_KEY, Script, anthropic_error, json_response, openai_error

from jobagent.llm import check_anthropic_key, check_openai_key

ANTHROPIC_MODEL = {
    "type": "model",
    "id": "claude-sonnet-5-5",
    "display_name": "Claude Sonnet 5.5",
    "created_at": "2026-01-01T00:00:00Z",
}
OPENAI_MODEL = {"id": "gpt-5", "object": "model", "created": 1, "owned_by": "openai"}


def anthropic(script: Script, **kwargs):
    return check_anthropic_key(FAKE_KEY, "claude-sonnet-5-5", http_client=script.client(), **kwargs)


def openai(script: Script, **kwargs):
    return check_openai_key(FAKE_KEY, "gpt-5", http_client=script.client(), **kwargs)


def test_a_good_key_is_ok_and_only_a_metadata_request_is_made():
    script = Script([json_response(ANTHROPIC_MODEL)])

    assert anthropic(script) == "ok"

    (request,) = script.requests
    assert request.method == "GET" and request.url.path == "/v1/models/claude-sonnet-5-5"
    assert request.content == b""  # no prompt, so no tokens


def test_only_a_401_means_the_key_is_rejected():
    assert (
        anthropic(Script([anthropic_error(401, "authentication_error", "bad key")])) == "rejected"
    )


def test_a_403_is_forbidden_not_rejected():
    assert anthropic(Script([anthropic_error(403, "permission_error", "no")])) == "forbidden"


def test_a_429_is_rate_limited_and_says_nothing_about_the_key():
    fast = {"retry-after-ms": "1"}
    answer = anthropic_error(429, "rate_limit_error", "slow", **fast)
    assert anthropic(Script([answer])) == "rate_limited"


def test_an_unknown_model_is_not_blamed_on_the_key():
    assert (
        anthropic(Script([anthropic_error(404, "not_found_error", "no model")])) == "unknown_model"
    )


def test_server_errors_are_unreachable_not_rejected():
    fast = {"retry-after-ms": "1"}
    assert anthropic(Script([anthropic_error(500, "api_error", "boom", **fast)])) == "unreachable"


def test_openai_follows_the_same_rules():
    assert openai(Script([json_response(OPENAI_MODEL)])) == "ok"
    assert openai(Script([openai_error(401, "invalid_request_error", "bad key")])) == "rejected"
    assert openai(Script([openai_error(403, "permission_error", "no")])) == "forbidden"
    assert (
        openai(Script([openai_error(404, "invalid_request_error", "no model")])) == "unknown_model"
    )
    assert openai(Script([openai_error(500, "server_error", "boom")])) == "unreachable"
