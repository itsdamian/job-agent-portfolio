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


# --- config check --features / --online --------------------------------------------------------

KEY = "sk-ant-not-a-real-key-0123456789"


@pytest.fixture
def features_env(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", "postgresql+psycopg://u:p@db:5432/x")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("JOBAGENT_GMAIL_TOKEN_JSON", raising=False)
    from jobagent.services import capabilities

    monkeypatch.setattr(capabilities, "probe_embedder", lambda settings, **k: "ok")
    monkeypatch.setattr(capabilities, "probe_gmail", lambda gmail: "ok")
    return capabilities


def test_plain_config_check_needs_no_key_and_exits_zero_so_the_healthcheck_stays_green(
    features_env,
):
    result = runner.invoke(app, ["config", "check"])

    assert result.exit_code == 0
    assert "jd_parse" not in result.output  # no feature list, no probes


def test_features_without_a_key_lists_what_is_off_and_exits_nonzero(features_env):
    result = runner.invoke(app, ["config", "check", "--features"])

    assert result.exit_code == 1
    assert "Configuration OK" in result.output
    assert "OFF" in result.output and "jd_parse" in result.output
    assert "needs ANTHROPIC_API_KEY" in result.output
    assert "DEGRADED screening_reason" in result.output
    assert "template" in result.output
    assert "Set ANTHROPIC_API_KEY" in result.output


def test_features_with_everything_set_exits_zero(features_env, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)

    result = runner.invoke(app, ["config", "check", "--features"])

    assert result.exit_code == 0
    assert "OFF" not in result.output and "DEGRADED" not in result.output
    assert KEY not in result.output


def test_online_reports_each_key_and_a_rejected_one_turns_the_features_off(
    features_env, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(
        features_env, "check_keys_online", lambda llm, **k: {"ANTHROPIC_API_KEY": "rejected"}
    )

    result = runner.invoke(app, ["config", "check", "--online"])

    assert result.exit_code == 1
    assert "ANTHROPIC_API_KEY: rejected" in result.output
    assert "was rejected by the API" in result.output
    assert KEY not in result.output


def test_online_with_a_good_key_exits_zero(features_env, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(
        features_env, "check_keys_online", lambda llm, **k: {"ANTHROPIC_API_KEY": "ok"}
    )

    result = runner.invoke(app, ["config", "check", "--online"])

    assert result.exit_code == 0 and "ANTHROPIC_API_KEY: ok" in result.output


def test_online_with_no_key_says_there_is_nothing_to_check(features_env):
    result = runner.invoke(app, ["config", "check", "--online"])

    assert "nothing to check online" in result.output


def test_plain_config_check_refuses_an_unusable_price_override_so_the_healthcheck_catches_it(
    features_env, monkeypatch
):
    monkeypatch.setenv("JOBAGENT_PRICE_OVERRIDES", '{"m": {"input": Infinity, "output": 1}}')

    result = runner.invoke(app, ["config", "check"])

    assert result.exit_code == 1
    assert "JOBAGENT_PRICE_OVERRIDES" in result.output + (
        result.stderr if result.stderr_bytes else ""
    )


def test_features_without_online_warns_that_a_set_key_is_unverified(features_env, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)

    result = runner.invoke(app, ["config", "check", "--features"])

    assert "does not mean it works" in result.output and "--online" in result.output
