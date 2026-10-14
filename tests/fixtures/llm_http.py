"""Scripted HTTP for the vendor SDKs. Both SDKs run on httpx2, so MockTransport comes from it.

No test here touches the network: the SDK is real, only the transport underneath is fake.
"""

import json
from dataclasses import dataclass, field

import httpx2

FAKE_KEY = "sk-test-0123456789-secret"


@dataclass
class Script:
    """Answers requests in order (the last answer repeats) and records every request."""

    answers: list[httpx2.Response | Exception]
    requests: list[httpx2.Request] = field(default_factory=list)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self))

    def body(self, index: int = 0) -> dict:
        return json.loads(self.requests[index].content)

    @property
    def violations(self) -> list[str]:
        """Prefill or forced tool_choice in any request actually sent (plan D2): newer
        models answer both with a 400, and structured outputs make them unnecessary."""
        found = []
        for i, request in enumerate(self.requests):
            body = json.loads(request.content)
            if "tool_choice" in body:
                found.append(f"request {i} sets tool_choice")
            if "tools" in body:
                found.append(f"request {i} sends tools")
            roles = [m.get("role") for m in body.get("messages", [])]
            if "assistant" in roles:
                found.append(f"request {i} has an assistant message")
            if roles and roles[-1] != "user":
                found.append(f"request {i} does not end with a user message")
        return found


def json_response(payload: dict, status: int = 200, **headers: str) -> httpx2.Response:
    return httpx2.Response(status, json=payload, headers=headers)


def anthropic_message(
    content: list[dict] | str,
    *,
    stop_reason: str = "end_turn",
    model: str = "claude-opus-5-5",
    input_tokens: int = 11,
    output_tokens: int = 7,
    stop_details: dict | None = None,
    iterations: list[dict] | None = None,
) -> httpx2.Response:
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    usage: dict = {"input_tokens": input_tokens, "output_tokens": output_tokens}
    if iterations is not None:
        usage["iterations"] = iterations
    return json_response(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "stop_details": stop_details,
            "usage": usage,
        }
    )


def iteration(kind: str, model: str, input_tokens: int = 5, output_tokens: int = 3) -> dict:
    """One usage.iterations entry: kind is "message" (a hop that ran) or "fallback_message"
    (the fallback hop whose output is the returned message)."""
    return {
        "type": kind,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
    }


def anthropic_error(status: int, error_type: str, message: str, **headers: str) -> httpx2.Response:
    payload = {"type": "error", "error": {"type": error_type, "message": message}}
    return json_response(payload, status, **headers)


def openai_completion(
    content: str | None,
    *,
    finish_reason: str = "stop",
    refusal: str | None = None,
    model: str = "gpt-5",
    prompt_tokens: int = 13,
    completion_tokens: int = 5,
) -> httpx2.Response:
    return json_response(
        {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": 1,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {"role": "assistant", "content": content, "refusal": refusal},
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
    )


def openai_error(status: int, error_type: str, message: str, **headers: str) -> httpx2.Response:
    payload = {"error": {"type": error_type, "message": message, "code": None, "param": None}}
    return json_response(payload, status, **headers)
