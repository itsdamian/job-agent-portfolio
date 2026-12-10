"""Is an API key accepted? One free metadata request, no tokens spent.

``GET /v1/models/{id}`` answers 401/403 for a bad key and 200 for a good one without running
a model. A model id the vendor does not know says nothing against the key, so it is reported
apart. Errors never include the key or the response body.
"""

from typing import Literal

import anthropic
import openai

KeyStatus = Literal["ok", "rejected", "unreachable", "unknown_model"]


def check_anthropic_key(
    api_key: str, model: str, *, timeout: float = 15.0, http_client: object | None = None
) -> KeyStatus:
    client = anthropic.Anthropic(
        api_key=api_key,
        max_retries=1,
        timeout=timeout,
        http_client=http_client,  # type: ignore[arg-type]
    )
    try:
        client.models.retrieve(model)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return "rejected"
    except anthropic.NotFoundError:
        return "unknown_model"
    except (anthropic.APIConnectionError, anthropic.APIStatusError):
        return "unreachable"
    return "ok"


def check_openai_key(
    api_key: str, model: str, *, timeout: float = 15.0, http_client: object | None = None
) -> KeyStatus:
    client = openai.OpenAI(
        api_key=api_key,
        max_retries=1,
        timeout=timeout,
        http_client=http_client,  # type: ignore[arg-type]
    )
    try:
        client.models.retrieve(model)
    except (openai.AuthenticationError, openai.PermissionDeniedError):
        return "rejected"
    except openai.NotFoundError:
        return "unknown_model"
    except (openai.APIConnectionError, openai.APIStatusError):
        return "unreachable"
    return "ok"
