"""A scripted provider for tests: registered answers in, recorded calls out.

An unregistered request fails loudly instead of returning a default, so a test never passes
because of an answer nobody wrote down. Error messages name the schema and the registered
markers but never echo the request text.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from jobagent.llm.base import (
    Effort,
    LLMError,
    LLMProvider,
    LLMUsage,
    StructuredResult,
    UserBlock,
    check_request,
    render_blocks,
)


class UnregisteredCallError(LLMError):
    """FakeProvider got a request that no registration answers."""


@dataclass(frozen=True, slots=True)
class RecordedCall:
    system: str
    user_blocks: tuple[UserBlock, ...]
    # The text the model would see (data blocks wrapped), for assertions.
    user_text: str
    schema: type[BaseModel]
    model: str
    effort: Effort | None
    max_tokens: int


@dataclass(slots=True)
class _Registration:
    response: BaseModel | Exception
    schema: type[BaseModel]
    contains: str | None
    times: int | None  # None = unlimited
    used: int = field(default=0)

    def matches(self, schema: type[BaseModel], user_text: str) -> bool:
        if self.times is not None and self.used >= self.times:
            return False
        if schema is not self.schema:
            return False
        return self.contains is None or self.contains in user_text


class FakeProvider(LLMProvider):
    def __init__(self) -> None:
        self.calls: list[RecordedCall] = []
        self._registrations: list[_Registration] = []

    def register(
        self,
        response: BaseModel | Exception,
        *,
        schema: type[BaseModel] | None = None,
        contains: str | None = None,
        times: int | None = None,
    ) -> None:
        """Answer matching requests with ``response`` (raised when it is an exception).

        A request matches when its schema is ``schema`` (default: the response's own class;
        required for an exception) and, if given, its user text contains ``contains``.
        Registrations are tried in order; ``times`` limits how often one answers, so
        ``register(bad, times=1)`` then ``register(good)`` scripts "fails once, then works".
        """
        if schema is None:
            if isinstance(response, Exception):
                raise ValueError("schema is required when registering an exception")
            schema = type(response)
        if times is not None and times < 1:
            raise ValueError("times must be at least 1")
        self._registrations.append(_Registration(response, schema, contains, times))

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
        user_text = "\n\n".join(render_blocks(user_blocks))
        self.calls.append(
            RecordedCall(system, tuple(user_blocks), user_text, schema, model, effort, max_tokens)
        )
        for reg in self._registrations:
            if reg.matches(schema, user_text):
                reg.used += 1
                if isinstance(reg.response, Exception):
                    raise reg.response
                return StructuredResult(
                    output=reg.response,  # type: ignore[arg-type]  # same class as schema
                    usage=LLMUsage(
                        input_tokens=len(system + user_text) // 4,
                        output_tokens=len(reg.response.model_dump_json()) // 4,
                        model=model,
                        stop_reason="end_turn",
                    ),
                )
        markers = [r.contains for r in self._registrations if r.schema is schema]
        raise UnregisteredCallError(
            f"no registered response for schema {schema.__name__} "
            f"(registered markers for it: {markers}; {len(self._registrations)} registrations "
            f"in total, {len(self.calls)} calls so far)"
        )
