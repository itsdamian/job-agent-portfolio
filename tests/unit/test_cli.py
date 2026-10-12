from importlib.metadata import version

import pytest
from typer.testing import CliRunner

from jobagent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("DATABASE_URL", "DATA_DIR", "TIMEZONE", "AUTH_MODE", "EMBEDDER_URL"):
        monkeypatch.delenv(f"JOBAGENT_{name}", raising=False)


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "version" in result.output
    assert "config" in result.output


def test_version_prints_package_version():
    result = runner.invoke(app, ["version"])

    assert result.exit_code == 0
    assert result.output.strip() == version("jobagent")


def test_version_does_not_need_settings():
    # DATABASE_URL is unset by the fixture; version must still work.
    result = runner.invoke(app, ["version"])

    assert result.exit_code == 0


def test_config_check_ok(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", "postgresql+psycopg://u:p@db:5432/x")

    result = runner.invoke(app, ["config", "check"])

    assert result.exit_code == 0
    assert "Configuration OK" in result.output


def test_config_check_missing_required_is_one_clear_line():
    result = runner.invoke(app, ["config", "check"])

    assert result.exit_code == 1
    assert result.stderr.strip() == (
        "Error: Invalid configuration: JOBAGENT_DATABASE_URL is required but not set"
    )
    assert "Traceback" not in result.output


def test_config_check_rejects_empty_database_url(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", "")

    result = runner.invoke(app, ["config", "check"])

    assert result.exit_code == 1
    assert result.stderr.strip() == (
        "Error: Invalid configuration: JOBAGENT_DATABASE_URL is set but empty"
    )


@pytest.mark.parametrize(
    "command", [["db", "upgrade"], ["db", "downgrade", "base"], ["db", "current"]]
)
def test_db_commands_without_database_url_fail_with_one_line(command):
    result = runner.invoke(app, command)

    assert result.exit_code == 1
    assert result.stderr.strip() == (
        "Error: Invalid configuration: JOBAGENT_DATABASE_URL is required but not set"
    )


def test_db_upgrade_rejects_non_postgres_url(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", "mysql://u:secretpw@db/x")

    result = runner.invoke(app, ["db", "upgrade"])

    assert result.exit_code == 1
    assert result.stderr.strip() == (
        "Error: Invalid configuration: JOBAGENT_DATABASE_URL: "
        "must start with postgresql:// or postgresql+psycopg://"
    )
    assert "secretpw" not in result.output


def test_db_downgrade_requires_revision(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", "postgresql://u:p@db/x")

    result = runner.invoke(app, ["db", "downgrade"])

    assert result.exit_code == 2


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user:p@ss/w:rd@db:5432/x",  # host would be 'ss'
        "postgresql://user:pw@db:p#ss/x",  # port not an integer
    ],
)
def test_config_check_rejects_unencoded_password_in_one_line(monkeypatch, url):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", url)

    result = runner.invoke(app, ["config", "check"])

    assert result.exit_code == 1
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("Error: Invalid configuration: JOBAGENT_DATABASE_URL")
    assert "p@ss" not in result.output and "w:rd" not in result.output
    assert "p#ss" not in result.output
