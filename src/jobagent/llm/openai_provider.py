"""OpenAI implementation (plan D2): used for the claim_supported judge.

Uses ``chat.completions.parse``. The SDK raises ``LengthFinishReasonError`` and
``ContentFilterFinishReasonError`` before it touches the content, and leaves
``message.refusal`` set (with no parsed value) when the model declines, so the stop
conditions are known before any output is read.
"""

from collections.abc import Sequence

import openai
from openai.types.chat import ChatCompletion
from pydantic import BaseModel, ValidationError

from jobagent.llm.base import (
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


class OpenAIProvider(LLMProvider):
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
        self._client = openai.OpenAI(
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
        # Models without a reasoning setting reject reasoning_effort, so only send it on request.
        extra: dict[str, object] = {} if effort is None else {"reasoning_effort": effort}
        texts = render_blocks(user_blocks)
        # Errors are built inside the except blocks but raised after them, so the SDK or
        # pydantic exception (they carry the response body or the model output) is not left
        # on __context__.
        failure: LLMError | None = None
        try:
            completion = self._client.chat.completions.parse(
                model=model,
                max_completion_tokens=max_tokens,
                response_format=schema,
                messages=[
                    {"role": "system", "content": system_with_notice(system, user_blocks)},
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": t} for t in texts],
                    },
                ],
                **extra,  # type: ignore[arg-type]
            )
        except openai.LengthFinishReasonError as exc:
            failure = LLMMaxTokensError(model, max_tokens).with_usage(
                _usage_of(exc.completion, "length")
            )
        except openai.ContentFilterFinishReasonError:
            failure = LLMRefusalError(model, "content_filter")  # the SDK drops the completion
        # KNOWN GAP: parse() raises these two before handing the completion back, so a billed
        # call that ends in a content filter or a schema mismatch is recorded with no usage
        # (0 tokens, cost 0). Rare on the optional judge; avoiding it means calling create()
        # and parsing here, which is not worth it until OpenAI carries real spend.
        except ValidationError as exc:  # the SDK parsing the content against the schema
            failure = LLMResponseError(
                f"{model} output does not match {schema.__name__}: {describe_validation_error(exc)}"
            )
        except openai.APIStatusError as exc:
            failure = status_error("OpenAI", exc.status_code, exc.body)
        except openai.APIConnectionError as exc:  # includes timeouts
            failure = LLMConnectionError(f"cannot reach the OpenAI API ({type(exc).__name__})")
        if failure is not None:
            raise failure

        if len(completion.choices) != 1:
            raise LLMResponseError(
                f"{model} returned {len(completion.choices)} choices, expected 1"
            )
        choice = completion.choices[0]
        message = choice.message
        usage = _usage_of(completion, choice.finish_reason)
        if message.refusal:
            raise LLMRefusalError(completion.model).with_usage(usage)
        if choice.finish_reason != "stop":
            raise LLMResponseError(
                f"{completion.model} stopped with unexpected reason {choice.finish_reason}"
            ).with_usage(usage)
        if message.parsed is None:
            raise LLMResponseError(f"{completion.model} returned no content").with_usage(usage)

        return StructuredResult(output=message.parsed, usage=usage)


def _usage_of(completion: ChatCompletion, stop_reason: str) -> LLMUsage:
    """Token counts of a completion; 0 when the API sent no usage block."""
    usage = completion.usage
    return LLMUsage(
        input_tokens=usage.prompt_tokens if usage else 0,
        output_tokens=usage.completion_tokens if usage else 0,
        model=completion.model,
        stop_reason=stop_reason,
    )
