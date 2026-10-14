"""Access control (plan D10, D14): none on a local machine, a bearer token before the API is
exposed. Cloud IAP or Cloudflare Access in front of the API is the alternative; this is the
minimum that must exist before the port leaves 127.0.0.1."""

import hmac

from fastapi import Request
from fastapi.responses import JSONResponse

PUBLIC_PATHS = frozenset({"/api/healthz"})


def check_token(header: str | None, expected: str) -> bool:
    """``Authorization: Bearer <token>`` equals ``expected`` (constant-time comparison)."""
    if not header:
        return False
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    return hmac.compare_digest(token.strip().encode(), expected.encode())


def unauthorized() -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "unauthorized", "message": "a valid bearer token is required"}},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_token(request: Request, call_next, *, token: str):
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)
    if not check_token(request.headers.get("authorization"), token):
        return unauthorized()
    return await call_next(request)
