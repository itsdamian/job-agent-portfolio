from importlib.metadata import version

import pytest
from typer.testing import CliRunner

from jobagent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("DATABASE_URL", "DATA_DIR", "TIMEZONE", "AUTH_MODE"):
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
