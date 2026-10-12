"""One-line database errors without passwords (offline: nothing listens on port 1)."""

import psycopg
import pytest
from alembic.util.exc import CommandError
from sqlalchemy.exc import OperationalError, ProgrammingError
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.storage.migrate import DatabaseCommandError, _database_errors, _scrub

SECRET = "s3cr3t%pw"
URL = "postgresql://user:s3cr3t%25pw@127.0.0.1:1/jobagent"  # port 1: connection refused


@pytest.mark.parametrize(
    "command", [["db", "upgrade"], ["db", "downgrade", "base"], ["db", "current"]]
)
def test_unreachable_database_is_one_line_without_password(monkeypatch, command):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", URL)

    result = CliRunner().invoke(app, command)

    assert result.exit_code == 1
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("Error: cannot connect to the database:")
    assert "Traceback" not in result.output
    assert SECRET not in result.output and "s3cr3t%25pw" not in result.output


def raise_inside(exc: BaseException, url: str = URL) -> str:
    with pytest.raises(DatabaseCommandError) as exc_info:
        with _database_errors(url):
            raise exc
    message = str(exc_info.value)
    assert "\n" not in message
    assert exc_info.value.__cause__ is None
    return message


def test_insufficient_privilege_is_permission_denied():
    orig = psycopg.errors.InsufficientPrivilege("permission denied for schema public")
    message = raise_inside(ProgrammingError("CREATE TABLE x ()", {}, orig))

    assert message == "permission denied: permission denied for schema public"


def test_operational_error_is_connection_failure():
    orig = psycopg.OperationalError("connection failed: timeout expired\nmore detail")
    message = raise_inside(OperationalError("SELECT 1", {}, orig))

    assert message == "cannot connect to the database: connection failed: timeout expired"


def test_other_driver_error_is_migration_failure():
    orig = psycopg.errors.DuplicateTable('relation "rule" already exists')
    message = raise_inside(ProgrammingError("CREATE TABLE rule ()", {}, orig))

    assert message == 'migration failed: relation "rule" already exists'


def test_alembic_command_error_is_reported():
    message = raise_inside(CommandError("Can't locate revision identified by 'zzz'"))

    assert message == "migration command failed: Can't locate revision identified by 'zzz'"


@pytest.mark.parametrize("form", ["s3cr3t%pw", "s3cr3t%25pw"])
def test_password_is_scrubbed_from_messages(form):
    orig = psycopg.OperationalError(f'password "{form}" rejected for user "user"')
    message = raise_inside(OperationalError("", {}, orig))

    assert SECRET not in message and "s3cr3t%25pw" not in message
    assert "***" in message


def test_unrelated_exceptions_pass_through():
    with pytest.raises(KeyError):
        with _database_errors(URL):
            raise KeyError("bug")


@pytest.mark.parametrize(
    ("url", "echoed"),
    [
        # lowercase hex as typed in the URL
        ("postgresql://user:p%40ss%2fw@db/x", "p%40ss%2fw"),
        ("postgresql://user:p%40ss%2fw@db/x", "p%40ss%2Fw"),  # uppercase variant
        ("postgresql://user:p%40ss%2fw@db/x", "p@ss/w"),  # decoded
        # partially encoded: only '@' encoded, '!' left as is
        ("postgresql://user:pa%40ss!x@db/x", "pa%40ss!x"),
        ("postgresql://user:pa%40ss!x@db/x", "pa%40ss%21x"),  # fully encoded form
        ("postgresql://user:pa%40ss!x@db/x", "pa@ss!x"),
        # unparseable URL (bad port): the raw text is still scrubbed
        ("postgresql://user:s3cr3t@db:notaport/x", "s3cr3t"),
    ],
)
def test_every_spelling_of_the_password_is_scrubbed(url, echoed):
    message = _scrub(f'auth failed: password "{echoed}" for user "user"', url)

    assert echoed not in message
    assert message == 'auth failed: password "***" for user "user"'


def test_scrub_without_password_leaves_message_alone():
    message = "connection refused"

    assert _scrub(message, "postgresql://user@db/x") == message
    assert _scrub(message, "postgresql://db/x") == message
