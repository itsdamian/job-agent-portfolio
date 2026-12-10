"""Is an API key accepted? One free metadata request, no tokens spent.

``GET /v1/models/{id}`` answers 401/403 for a bad key and 200 for a good one without running
a model. A model id the vendor does not know says nothing against the key, so it is reported
apart. Errors never include the key or the response body.
"""

from typing import Literal

import anthropic
import openai

# rejected: 401, the key is wrong or revoked. forbidden: 403, the key is valid but may not do
# this (a restricted key, a model it is not allowed). rate_limited: 429, says nothing about the
# key. Only "rejected" turns features off.
KeyStatus = Literal["ok", "rejected", "forbidden", "rate_limited", "unreachable", "unknown_model"]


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
    except anthropic.AuthenticationError:
        return "rejected"
    except anthropic.PermissionDeniedError:
        return "forbidden"
    except anthropic.NotFoundError:
        return "unknown_model"
    except anthropic.RateLimitError:
        return "rate_limited"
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
    except openai.AuthenticationError:
        return "rejected"
    except openai.PermissionDeniedError:
        return "forbidden"
    except openai.NotFoundError:
        return "unknown_model"
    except openai.RateLimitError:
        return "rate_limited"
    except (openai.APIConnectionError, openai.APIStatusError):
        return "unreachable"
    return "ok"
