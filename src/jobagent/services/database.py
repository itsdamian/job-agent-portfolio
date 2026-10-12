"""Database schema use cases for the entry points (cli may not import storage directly)."""

from jobagent.settings import load_settings
from jobagent.storage import migrate
from jobagent.storage.db import InvalidDatabaseURLError
from jobagent.storage.migrate import DatabaseCommandError

__all__ = [
    "DatabaseCommandError",
    "InvalidDatabaseURLError",
    "current_revision",
    "downgrade",
    "upgrade",
]


def upgrade(revision: str = "head", url: str | None = None) -> None:
    migrate.upgrade(url or load_settings().database_url, revision)


def downgrade(revision: str, url: str | None = None) -> None:
    migrate.downgrade(url or load_settings().database_url, revision)


def current_revision(url: str | None = None) -> str | None:
    return migrate.current(url or load_settings().database_url)
