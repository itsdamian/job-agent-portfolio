"""Database URL handling."""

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
