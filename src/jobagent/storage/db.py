"""Database URL handling, engines and password-safe error messages."""

import re
from urllib.parse import quote

from sqlalchemy import Engine, create_engine, pool
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

_PLAIN_SCHEMES = ("postgresql://", "postgres://")
_PSYCOPG_SCHEME = "postgresql+psycopg://"


class InvalidDatabaseURLError(ValueError):
    """The database URL cannot be used. Messages never include the URL (it holds secrets)."""


def to_sqlalchemy_url(url: str) -> str:
    """Return a SQLAlchemy URL for psycopg 3.

    Plain ``postgresql://`` / ``postgres://`` URLs get the psycopg driver; URLs that already
    name the psycopg driver are kept. Anything else is rejected.
    """
    for scheme in _PLAIN_SCHEMES:
        if url.startswith(scheme):
            converted = _PSYCOPG_SCHEME + url[len(scheme) :]
            break
    else:
        if not url.startswith(_PSYCOPG_SCHEME):
            scheme = url.split("://", 1)[0] if "://" in url else "<none>"
            raise InvalidDatabaseURLError(
                "database URL must start with postgresql:// or postgresql+psycopg:// "
                f"(got scheme: {scheme})"
            )
        converted = url
    try:
        parsed = make_url(converted)
        # An unencoded '@' or '/' in the password is not an error to SQLAlchemy; it shifts
        # parts of the password into the host or the database name.
        database = parsed.database or ""
        if "@" in (parsed.host or "") or "@" in database or "/" in database:
            raise ValueError("mis-parsed")
    except (ValueError, ArgumentError):
        raise InvalidDatabaseURLError(
            "database URL is malformed (special characters in the password must be percent-encoded)"
        ) from None
    return converted


def make_engine(url: str) -> Engine:
    """An engine for short-lived CLI and service work (no pooled connections kept around)."""
    return create_engine(to_sqlalchemy_url(url), poolclass=pool.NullPool)


def first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "unknown error")


def _password_forms(url: str) -> set[str]:
    """Every spelling of the password a message might echo.

    The raw text between ':' and '@' in the URL (as typed: lowercase hex, partial encoding),
    the decoded password, and its fully percent-encoded form in both hex cases.
    """
    forms = set()
    userinfo = url.split("://", 1)[-1].rpartition("@")[0]
    if ":" in userinfo:
        forms.add(userinfo.partition(":")[2])
    try:
        decoded = make_url(url).password
    except (ValueError, ArgumentError):  # an unparseable URL still gets its raw form scrubbed
        decoded = None
    if decoded:
        encoded = quote(decoded, safe="")
        forms |= {decoded, encoded, re.sub(r"%[0-9A-F]{2}", lambda m: m.group().lower(), encoded)}
    return {form for form in forms if form}


def scrub_password(message: str, url: str) -> str:
    """``message`` with every spelling of the URL's password replaced by ``***``."""
    # Longest first, so a shorter form cannot leave part of a longer one behind.
    for form in sorted(_password_forms(url), key=len, reverse=True):
        message = message.replace(form, "***")
    return message
