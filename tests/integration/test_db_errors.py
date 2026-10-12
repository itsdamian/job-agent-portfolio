"""CLI database errors on a real server: one line, exit 1, no password."""

import uuid
from urllib.parse import quote

import psycopg
import pytest
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.services import database
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

PASSWORD = "pw-s3cret@x"


def run(monkeypatch, url: str, *args: str):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", url)
    return CliRunner().invoke(app, ["db", *args])


def assert_one_line_error(result, prefix: str, password: str) -> None:
    assert result.exit_code == 1, result.output
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1, result.stderr
    assert lines[0].startswith(f"Error: {prefix}"), lines[0]
    assert "Traceback" not in result.output
    if password:
        assert password not in result.output
        assert quote(password, safe="") not in result.output


def test_wrong_password_is_connection_error(monkeypatch, empty_db_url):
    url = make_url(empty_db_url).set(password=PASSWORD).render_as_string(hide_password=False)

    result = run(monkeypatch, url, "upgrade")

    assert_one_line_error(result, "cannot connect to the database:", PASSWORD)


@pytest.mark.parametrize("command", [("upgrade",), ("downgrade", "base")])
def test_permission_denied(monkeypatch, postgres_admin_url, command):
    # A login role that does not own the database cannot create the extension or tables.
    db_url = create_database(postgres_admin_url)
    if command[0] == "downgrade":
        database.upgrade(url=db_url)
    role = f"r_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(postgres_admin_url, autocommit=True) as conn:
        conn.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{PASSWORD}'")
    url = (
        make_url(db_url).set(username=role, password=PASSWORD).render_as_string(hide_password=False)
    )

    result = run(monkeypatch, url, *command)

    assert_one_line_error(result, "permission denied:", PASSWORD)


def test_migration_failure_from_conflicting_table(monkeypatch, empty_db_url):
    with psycopg.connect(empty_db_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE rule (id int)")

    result = run(monkeypatch, empty_db_url, "upgrade")

    assert_one_line_error(result, "migration failed:", "")
    assert 'relation "rule" already exists' in result.stderr
    assert database.current_revision(empty_db_url) is None  # the migration rolled back


def test_unknown_revision_is_migration_command_error(monkeypatch, empty_db_url):
    result = run(monkeypatch, empty_db_url, "downgrade", "zzz")

    assert_one_line_error(result, "migration command failed:", "")
