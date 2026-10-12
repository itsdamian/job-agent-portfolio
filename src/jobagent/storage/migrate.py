"""Run the packaged Alembic migrations programmatically (no alembic.ini)."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import psycopg
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.util.exc import CommandError
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, DBAPIError, SQLAlchemyError

from jobagent.storage.db import to_sqlalchemy_url

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


class DatabaseCommandError(Exception):
    """A migration command failed. The message is one line and never contains the password."""


def _first_line(text: str) -> str:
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


def _scrub(message: str, url: str) -> str:
    # Longest first, so a shorter form cannot leave part of a longer one behind.
    for form in sorted(_password_forms(url), key=len, reverse=True):
        message = message.replace(form, "***")
    return message


@contextmanager
def _database_errors(url: str) -> Iterator[None]:
    """Turn driver, SQLAlchemy and Alembic exceptions into a one-line DatabaseCommandError."""
    try:
        yield
    except (SQLAlchemyError, psycopg.Error, CommandError) as exc:
        orig = exc.orig if isinstance(exc, DBAPIError) else exc
        if isinstance(orig, psycopg.errors.InsufficientPrivilege):
            kind = "permission denied"
        elif isinstance(orig, psycopg.OperationalError):
            kind = "cannot connect to the database"
        elif isinstance(orig, CommandError):
            kind = "migration command failed"
        else:
            kind = "migration failed"
        detail = _scrub(_first_line(str(orig)), url)
        raise DatabaseCommandError(f"{kind}: {detail}") from None


def alembic_config(url: str) -> Config:
    """Alembic config pointing at the packaged migrations.

    The URL is passed in ``config.attributes`` instead of the ``sqlalchemy.url`` option so
    that percent-encoded passwords are not mangled by ConfigParser ``%`` interpolation.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["sqlalchemy_url"] = to_sqlalchemy_url(url)
    return config


def upgrade(url: str, revision: str = "head") -> None:
    with _database_errors(url):
        command.upgrade(alembic_config(url), revision)


def downgrade(url: str, revision: str) -> None:
    with _database_errors(url):
        command.downgrade(alembic_config(url), revision)


def current(url: str) -> str | None:
    """The database's current revision, or None when no migration has been applied."""
    engine = create_engine(to_sqlalchemy_url(url), poolclass=pool.NullPool)
    try:
        with _database_errors(url), engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()
