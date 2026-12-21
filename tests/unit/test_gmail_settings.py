import json

import pytest
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.ingest.gmail import TOKEN_KEY, GmailAuthError, GmailClient, GmailConfigError
from jobagent.services import gmail as gmail_service
from jobagent.settings import GmailSettings, SettingsError, load_gmail_settings
from jobagent.storage.files import LocalFileStore

VARS = (
    "JOBAGENT_GMAIL_LABEL",
    "JOBAGENT_GMAIL_NEWER_THAN_DAYS",
    "JOBAGENT_GMAIL_SENDER_DOMAINS",
    "JOBAGENT_GMAIL_TOKEN_JSON",
    "JOBAGENT_GMAIL_CLIENT_SECRET_FILE",
    "JOBAGENT_DATA_DIR",
)
TOKEN = json.dumps(
    {
        "token": "ya29.x",
        "refresh_token": "SECRET-REFRESH",
        "client_id": "id",
        "client_secret": "secret",
        "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
    }
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in VARS:
        monkeypatch.delenv(name, raising=False)


def test_defaults_follow_the_plan():
    settings = load_gmail_settings()

    assert settings.gmail_label == "job-alerts"
    assert settings.gmail_newer_than_days == 3
    assert settings.gmail_sender_domains == ["linkedin.com", "indeed.com"]
    assert settings.gmail_token_json is None
    assert settings.gmail_client_secret_file is None


def test_overrides_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBAGENT_GMAIL_LABEL", "my_jobs")
    monkeypatch.setenv("JOBAGENT_GMAIL_NEWER_THAN_DAYS", "7")
    monkeypatch.setenv("JOBAGENT_GMAIL_SENDER_DOMAINS", " LinkedIn.com , mail.indeed.com ,")
    monkeypatch.setenv("JOBAGENT_GMAIL_CLIENT_SECRET_FILE", str(tmp_path / "c.json"))

    settings = load_gmail_settings()

    assert settings.gmail_label == "my_jobs"
    assert settings.gmail_newer_than_days == 7
    assert settings.gmail_sender_domains == ["linkedin.com", "mail.indeed.com"]
    assert settings.gmail_client_secret_file == tmp_path / "c.json"


@pytest.mark.parametrize(
    "label",
    ["job alerts", 'x" OR in:anywhere', "-in:inbox", "a:b", "x" * 65, "{a b}", "label:x", "a/b"],
)
def test_labels_cannot_inject_search_operators(monkeypatch, label):
    monkeypatch.setenv("JOBAGENT_GMAIL_LABEL", label)

    with pytest.raises(SettingsError, match="JOBAGENT_GMAIL_LABEL"):
        load_gmail_settings()


@pytest.mark.parametrize("days", ["0", "-1", "31", "abc", "2.5"])
def test_window_is_bounded(monkeypatch, days):
    monkeypatch.setenv("JOBAGENT_GMAIL_NEWER_THAN_DAYS", days)

    with pytest.raises(SettingsError, match="JOBAGENT_GMAIL_NEWER_THAN_DAYS"):
        load_gmail_settings()


@pytest.mark.parametrize(
    "value",
    ["linkedin", "@linkedin.com", "https://linkedin.com", "a b.com", "a@b.com", ".", "x_y.com"],
)
def test_sender_domains_must_be_bare_domains(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_GMAIL_SENDER_DOMAINS", value)

    with pytest.raises(SettingsError, match="JOBAGENT_GMAIL_SENDER_DOMAINS"):
        load_gmail_settings()


def test_blank_values_count_as_unset(monkeypatch):
    # docker compose passes an unset ${VAR} as "".
    monkeypatch.setenv("JOBAGENT_GMAIL_TOKEN_JSON", "  ")
    monkeypatch.setenv("JOBAGENT_GMAIL_CLIENT_SECRET_FILE", "")

    settings = load_gmail_settings()

    assert settings.gmail_token_json is None
    assert settings.gmail_client_secret_file is None


def test_token_never_appears_in_repr_or_dump(monkeypatch):
    monkeypatch.setenv("JOBAGENT_GMAIL_TOKEN_JSON", TOKEN)

    settings = load_gmail_settings()

    assert "SECRET-REFRESH" not in repr(settings)
    assert "SECRET-REFRESH" not in settings.model_dump_json()
    assert settings.gmail_token_json.get_secret_value() == TOKEN


# --- services ------------------------------------------------------------------------------


def test_build_client_from_the_stored_token(tmp_path):
    LocalFileStore(tmp_path).put(TOKEN_KEY, TOKEN.encode())
    settings = GmailSettings(
        data_dir=tmp_path,
        gmail_label="jobs",
        gmail_newer_than_days=5,
        gmail_sender_domains=["a.com"],
    )

    client = gmail_service.build_gmail_client(settings)

    assert isinstance(client, GmailClient)
    assert client.query == "label:jobs newer_than:5d"


def test_build_client_prefers_the_environment_token(tmp_path):
    settings = GmailSettings(data_dir=tmp_path, gmail_token_json=TOKEN)

    assert gmail_service.build_gmail_client(settings).query == "label:job-alerts newer_than:3d"


def test_build_client_without_any_token_says_to_authorise(tmp_path):
    with pytest.raises(GmailAuthError, match="jobagent gmail auth"):
        gmail_service.build_gmail_client(GmailSettings(data_dir=tmp_path))


def test_authorize_needs_the_client_file_setting(tmp_path):
    with pytest.raises(GmailConfigError, match="JOBAGENT_GMAIL_CLIENT_SECRET_FILE is not set"):
        gmail_service.authorize(GmailSettings(data_dir=tmp_path))


def test_authorize_runs_the_flow_with_the_configured_file_and_store(tmp_path, monkeypatch):
    seen = {}

    def fake_flow(client_file, store, **options):
        seen["file"] = client_file
        seen["options"] = options
        store.put(TOKEN_KEY, b"{}")

    monkeypatch.setattr(gmail_service, "run_auth_flow", fake_flow)
    settings = GmailSettings(data_dir=tmp_path, gmail_client_secret_file=tmp_path / "client.json")

    gmail_service.authorize(settings)

    assert seen["file"] == str(tmp_path / "client.json")
    assert seen["options"] == {"bind_addr": "localhost", "port": 0, "open_browser": True}
    assert LocalFileStore(tmp_path).exists(TOKEN_KEY)

    gmail_service.authorize(settings, bind_addr="0.0.0.0", port=8765, open_browser=False)
    assert seen["options"] == {"bind_addr": "0.0.0.0", "port": 8765, "open_browser": False}


# --- CLI -----------------------------------------------------------------------------------

runner = CliRunner()


def test_cli_auth_reports_success_without_printing_the_token(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        gmail_service, "authorize", lambda settings, **options: seen.update(options)
    )
    monkeypatch.setattr(gmail_service, "check_token_scopes", lambda settings: None)

    result = runner.invoke(app, ["gmail", "auth"])

    assert result.exit_code == 0
    assert seen == {"bind_addr": "localhost", "port": 0, "open_browser": True}
    assert "read-only" in result.output
    assert "token" in result.output.lower()


def test_cli_auth_failure_is_one_line_and_exit_1(monkeypatch):
    def fail(settings, **options):
        raise GmailConfigError("JOBAGENT_GMAIL_CLIENT_SECRET_FILE is not set; point it at x")

    monkeypatch.setattr(gmail_service, "authorize", fail)

    result = runner.invoke(app, ["gmail", "auth"])

    assert result.exit_code == 1
    assert result.output.strip().splitlines() == [
        "Error: JOBAGENT_GMAIL_CLIENT_SECRET_FILE is not set; point it at x"
    ]


def test_cli_auth_rejects_bad_settings(monkeypatch):
    monkeypatch.setenv("JOBAGENT_GMAIL_LABEL", "bad label")

    result = runner.invoke(app, ["gmail", "auth"])

    assert result.exit_code == 1
    assert "JOBAGENT_GMAIL_LABEL" in result.output
    assert "Traceback" not in result.output


def test_cli_lists_the_gmail_command():
    result = runner.invoke(app, ["gmail", "--help"])

    assert result.exit_code == 0
    assert "auth" in result.output


def test_cli_auth_passes_the_container_options_through(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        gmail_service, "authorize", lambda settings, **options: seen.update(options)
    )
    monkeypatch.setattr(gmail_service, "check_token_scopes", lambda settings: None)

    result = runner.invoke(
        app, ["gmail", "auth", "--host", "0.0.0.0", "--port", "8765", "--no-browser"]
    )

    assert result.exit_code == 0
    assert seen == {"bind_addr": "0.0.0.0", "port": 8765, "open_browser": False}


def test_cli_auth_fails_when_the_stored_token_is_not_read_only(monkeypatch):
    from jobagent.ingest.gmail import GmailAuthError

    monkeypatch.setattr(gmail_service, "authorize", lambda settings, **options: None)

    def too_broad(settings):
        raise GmailAuthError("the Gmail token has permissions other than gmail.readonly")

    monkeypatch.setattr(gmail_service, "check_token_scopes", too_broad)

    result = runner.invoke(app, ["gmail", "auth"])

    assert result.exit_code == 1 and "other than gmail.readonly" in result.output
    assert "authorised" not in result.output
