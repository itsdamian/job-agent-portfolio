"""Anthropic implementation (plan D2): structured outputs, refusal fallback, typed errors.

Why ``messages.create`` and not ``messages.parse``: ``parse`` validates the text against the
schema inside the SDK, before the caller can look at ``stop_reason``. A truncated
(max_tokens) or refused answer then surfaces as a pydantic error that carries the model's
output. Here the schema goes out as ``output_config.format`` (the same wire format
``parse`` builds, via the SDK's own ``transform_schema``), ``stop_reason`` is checked
first, and only then is the text validated.

No assistant prefill and no forced ``tool_choice``: newer models answer both with a 400.
"""

from collections.abc import Sequence

import anthropic
from anthropic.types.beta import BetaMessage
from pydantic import BaseModel, ValidationError

from jobagent.llm.base import (
    DeclinedHop,
    Effort,
    LLMConnectionError,
    LLMError,
    LLMMaxTokensError,
    LLMProvider,
    LLMRefusalError,
    LLMResponseError,
    LLMUsage,
    StructuredResult,
    UserBlock,
    check_request,
    describe_validation_error,
    render_blocks,
    status_error,
    system_with_notice,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models whose requests ask the API to retry a refusal on a fallback model (plan D2).
_FALLBACK_FAMILIES = (
    "claude-opus-5",  # also matches claude-opus-5-5
    "claude-sonnet-5-5",
    "claude-fable-5-2",
    "claude-fable-5-1",
)


def uses_refusal_fallback(model: str) -> bool:
    return model.startswith(_FALLBACK_FAMILIES)


class AnthropicProvider(LLMProvider):
    def __init__(
        self,
        api_key: str,
        *,
        max_retries: int = 3,
        timeout: float = 300.0,
        base_url: str | None = None,
        http_client: object | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key is empty")
        # max_retries covers 408/409/429/5xx and connection errors, with exponential
        # backoff that honours the server's retry-after header.
        self._client = anthropic.Anthropic(
            api_key=api_key,
            max_retries=max_retries,
            timeout=timeout,
            base_url=base_url,
            http_client=http_client,  # type: ignore[arg-type]
        )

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
        check_request(system, user_blocks, model, max_tokens)
        output_config: dict[str, object] = {
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
        }
        if effort is not None:
            output_config["effort"] = effort
        extra: dict[str, object] = {}
        if uses_refusal_fallback(model):
            extra = {"fallbacks": "default", "betas": [FALLBACK_BETA]}

        texts = render_blocks(user_blocks)
        # Errors are built inside the except blocks but raised after them, so the SDK
        # exception (it carries the response body) is not left on __context__.
        failure: LLMError | None = None
        try:
            response = self._client.beta.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system_with_notice(system, user_blocks),
                messages=[
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": t} for t in texts],
                    }
                ],
                output_config=output_config,  # type: ignore[arg-type]
                **extra,  # type: ignore[arg-type]
            )
        except anthropic.APIStatusError as exc:
            failure = status_error("Anthropic", exc.status_code, exc.body)
        except anthropic.APIConnectionError as exc:  # includes timeouts
            failure = LLMConnectionError(f"cannot reach the Anthropic API ({type(exc).__name__})")
        if failure is not None:
            raise failure

        served, fallback_used = _serving_model(response)
        stop_reason = response.stop_reason or "unknown"
        # The call was billed whatever happens next, so every error below carries this.
        usage = LLMUsage(
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            model=served,
            stop_reason=stop_reason,
            fallback_used=fallback_used,
            declined=_declined_hops(response),
        )

        # Check why generation stopped before reading any content.
        if stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise LLMRefusalError(served, category).with_usage(usage)
        if stop_reason == "max_tokens":
            raise LLMMaxTokensError(served, max_tokens).with_usage(usage)
        if stop_reason != "end_turn":
            raise LLMResponseError(
                f"{served} stopped with unexpected reason {stop_reason}"
            ).with_usage(usage)

        # After a refusal fallback, only what follows the last fallback block is the answer.
        blocks = list(response.content)
        last_fallback = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
        text = "".join(b.text for b in blocks[last_fallback + 1 :] if b.type == "text")
        if not text.strip():
            raise LLMResponseError(f"{served} returned no text content").with_usage(usage)
        try:
            output = schema.model_validate_json(text)
        except ValidationError as exc:
            failure = LLMResponseError(
                f"{served} output does not match {schema.__name__}: "
                f"{describe_validation_error(exc)}"
            ).with_usage(usage)
        if failure is not None:
            raise failure

        return StructuredResult(output=output, usage=usage)


def _declined_hops(response: BetaMessage) -> tuple[DeclinedHop, ...]:
    """Attempts a refusal fallback gave up on. ``usage.iterations`` is the per-attempt record;
    top-level usage covers only the attempt that produced the returned message. Plain
    (non-fallback) calls may list one ``message`` entry too, which is the call itself, so
    hops count only when a ``fallback_message`` entry shows a fallback happened."""
    iterations = response.usage.iterations or []
    if not any(i.type == "fallback_message" for i in iterations):
        return ()
    return tuple(
        DeclinedHop(i.model, i.input_tokens, i.output_tokens)
        for i in iterations
        if i.type == "message"
    )


def _serving_model(response: BetaMessage) -> tuple[str, bool]:
    """(model that actually answered, whether a refusal fallback happened).

    The top-level ``model`` is not reliable after a fallback. A refusal in the middle of
    the output keeps the primary model there and marks the hand-over with a ``fallback``
    block whose ``to.model`` is the new model. A refusal before any output leaves no such
    block; ``usage.iterations`` then holds a ``fallback_message`` entry for the serving
    model. Order: last fallback block, then that iteration entry, then ``model``.
    """
    seams = [b for b in response.content if b.type == "fallback"]
    if seams:
        return seams[-1].to.model, True
    iterations = response.usage.iterations or []
    served = [i for i in iterations if i.type == "fallback_message"]
    if served:
        return served[-1].model, True
    return response.model, False
