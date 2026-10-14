from pathlib import Path

import pytest

from jobagent.settings import Settings, SettingsError, load_settings

DB_URL = "postgresql+psycopg://user:pw@db-host:5432/jobagent"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (
        "DATABASE_URL",
        "DATA_DIR",
        "TIMEZONE",
        "AUTH_MODE",
        "EMBEDDER_URL",
        "EMBEDDER_TIMEOUT",
        "EMBEDDER_BATCH_SIZE",
    ):
        monkeypatch.delenv(f"JOBAGENT_{name}", raising=False)


def test_loads_required_and_defaults(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)

    settings = load_settings()

    assert settings.database_url == DB_URL
    assert settings.data_dir == Path("data")
    assert settings.timezone == "Asia/Taipei"
    assert settings.auth_mode == "none"


def test_overrides_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JOBAGENT_TIMEZONE", "UTC")
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "token")
    monkeypatch.setenv("JOBAGENT_API_TOKEN", "a-long-enough-test-token")

    settings = load_settings()

    assert settings.data_dir == tmp_path
    assert settings.timezone == "UTC"
    assert settings.auth_mode == "token"


def test_missing_database_url_gives_one_line_error():
    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    assert "JOBAGENT_DATABASE_URL is required but not set" in message


def test_unprefixed_variable_is_ignored(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DB_URL)

    with pytest.raises(SettingsError, match="JOBAGENT_DATABASE_URL"):
        load_settings()


def test_invalid_auth_mode_rejected(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "basic")

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    assert message.startswith("Invalid configuration: JOBAGENT_AUTH_MODE")


def test_dotenv_file_is_not_read(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(f"JOBAGENT_DATABASE_URL={DB_URL}\n")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SettingsError):
        load_settings()


def test_no_localhost_in_defaults():
    for name, field in Settings.model_fields.items():
        assert "localhost" not in str(field.default), name
        assert "127.0.0.1" not in str(field.default), name


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_database_url_rejected(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", value)

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    assert message == "Invalid configuration: JOBAGENT_DATABASE_URL is set but empty"


def test_database_url_surrounding_whitespace_stripped(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", f"  {DB_URL}\n")

    assert load_settings().database_url == DB_URL


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_timezone_rejected(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_TIMEZONE", value)

    with pytest.raises(SettingsError, match="JOBAGENT_TIMEZONE is set but empty"):
        load_settings()


@pytest.mark.parametrize("value", ["Mars/Base", "Asia/Taipe", "../etc/passwd", "/etc/localtime"])
def test_unknown_timezone_rejected(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_TIMEZONE", value)

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    assert message.startswith("Invalid configuration: JOBAGENT_TIMEZONE")
    assert "Value error" not in message
    assert "unknown IANA timezone" in message


@pytest.mark.parametrize("value", ["UTC", "Europe/Berlin", "America/New_York"])
def test_valid_timezones_accepted(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_TIMEZONE", value)

    assert load_settings().timezone == value


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_data_dir_rejected(monkeypatch, value):
    # Path("") would silently become the current directory.
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_DATA_DIR", value)

    with pytest.raises(SettingsError, match="JOBAGENT_DATA_DIR"):
        load_settings()


def test_multiple_problems_reported_on_one_line(monkeypatch):
    monkeypatch.setenv("JOBAGENT_TIMEZONE", "Mars/Base")
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "basic")

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    for name in ("JOBAGENT_DATABASE_URL", "JOBAGENT_TIMEZONE", "JOBAGENT_AUTH_MODE"):
        assert name in message


def test_error_does_not_echo_secret_values(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "s3cret-token")

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    assert "s3cret-token" not in str(exc_info.value)
    assert "pw@" not in str(exc_info.value)


SECRET = "s3cr3t"


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        # unencoded '@' and '/' : host would become 'ss', database 'w:rd@db:5432/x'
        (f"postgresql://user:{SECRET}@ss/w:rd@db:5432/x", "looks mis-parsed"),
        # unencoded '@' : host would become 'ss@db'
        (f"postgresql://user:{SECRET}@ss@db:5432/x", "looks mis-parsed"),
        # unencoded ':' after the host part leaves a non-numeric port
        (f"postgresql://user:pw@db:{SECRET}/x", "cannot be parsed"),
        (f"postgresql://user:{SECRET}@db:/x", "cannot be parsed"),
        (f"postgresql://user:{SECRET}@/x", "has no host"),
        (f"postgresql:///x?password={SECRET}", "has no host"),
        (f"postgresql://user:{SECRET}@db:0/x", "port outside 1-65535"),
        (f"postgresql://user:{SECRET}@db:70000/x", "port outside 1-65535"),
        (f"mysql://user:{SECRET}@db:3306/x", "must start with postgresql://"),
        (f"user:{SECRET}@db:5432/x", "cannot be parsed"),
    ],
)
def test_unusable_database_url_rejected_without_leaking_password(monkeypatch, url, reason):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", url)

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    assert message.startswith("Invalid configuration: JOBAGENT_DATABASE_URL")
    assert reason in message
    assert SECRET not in message


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user:p%40ss%2Fw%3Ard@db:5432/jobagent",  # encoded @ / :
        "postgresql+psycopg://user:p%23ss@db/jobagent",  # encoded '#', no port
        "postgres://user@db:1/jobagent",
        "postgresql://user:pw@db:65535/jobagent",
        "postgresql://user:pw@db",
    ],
)
def test_well_formed_database_urls_accepted(monkeypatch, url):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", url)

    assert load_settings().database_url == url


def test_embedder_settings_defaults(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)

    settings = load_settings()

    assert settings.embedder_url is None
    assert settings.embedder_timeout == 180.0
    assert settings.embedder_batch_size == 16


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_embedder_url_counts_as_unset(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_EMBEDDER_URL", value)

    assert load_settings().embedder_url is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://embedder:8000", "http://embedder:8000"),
        ("http://embedder:8000/", "http://embedder:8000"),
        (" https://embed.example.com/v1/ ", "https://embed.example.com/v1"),
    ],
)
def test_embedder_url_accepted(monkeypatch, value, expected):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_EMBEDDER_URL", value)

    assert load_settings().embedder_url == expected


@pytest.mark.parametrize("value", ["embedder:8000", "ftp://embedder", "http://", "http:///embed"])
def test_embedder_url_rejected(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_EMBEDDER_URL", value)

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "\n" not in message
    assert "JOBAGENT_EMBEDDER_URL: must be an http:// or https:// URL with a host" in message


@pytest.mark.parametrize(
    ("name", "value", "ok"),
    [
        ("EMBEDDER_TIMEOUT", "0", False),
        ("EMBEDDER_TIMEOUT", "0.1", True),
        ("EMBEDDER_TIMEOUT", "600", True),
        ("EMBEDDER_TIMEOUT", "601", False),
        ("EMBEDDER_TIMEOUT", "soon", False),
        ("EMBEDDER_BATCH_SIZE", "0", False),
        ("EMBEDDER_BATCH_SIZE", "1", True),
        ("EMBEDDER_BATCH_SIZE", "64", True),
        ("EMBEDDER_BATCH_SIZE", "65", False),
    ],
)
def test_embedder_numeric_bounds(monkeypatch, name, value, ok):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv(f"JOBAGENT_{name}", value)

    if ok:
        load_settings()
    else:
        with pytest.raises(SettingsError, match=f"JOBAGENT_{name}"):
            load_settings()


def test_preference_file_default_and_override(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.delenv("JOBAGENT_PREFERENCE_FILE", raising=False)
    assert load_settings().preference_file == Path("data/preference.yaml")

    monkeypatch.setenv("JOBAGENT_PREFERENCE_FILE", str(tmp_path / "p.yaml"))
    assert load_settings().preference_file == tmp_path / "p.yaml"


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_preference_file_rejected(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_PREFERENCE_FILE", value)

    with pytest.raises(SettingsError, match="JOBAGENT_PREFERENCE_FILE"):
        load_settings()


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", False), ("  ", False), ("false", False), ("0", False), ("true", True), ("1", True)],
)
def test_demo_mode_values(monkeypatch, value, expected):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_DEMO_MODE", value)

    assert load_settings().demo_mode is expected


def test_demo_mode_defaults_to_false(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.delenv("JOBAGENT_DEMO_MODE", raising=False)

    assert load_settings().demo_mode is False


def test_invalid_demo_mode_is_one_line(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_DEMO_MODE", "maybe")

    with pytest.raises(SettingsError) as exc_info:
        load_settings()

    assert "\n" not in str(exc_info.value)
    assert "JOBAGENT_DEMO_MODE" in str(exc_info.value)


@pytest.mark.parametrize(("value", "weight"), [(None, 0.6), ("0.25", 0.25), ("0", 0.0), ("1", 1.0)])
def test_screen_relevance_weight(monkeypatch, value, weight):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    if value is None:
        monkeypatch.delenv("JOBAGENT_SCREEN_RELEVANCE_WEIGHT", raising=False)
    else:
        monkeypatch.setenv("JOBAGENT_SCREEN_RELEVANCE_WEIGHT", value)

    assert load_settings().screen_relevance_weight == weight


@pytest.mark.parametrize("value", ["-0.1", "1.5", "abc"])
def test_screen_relevance_weight_must_be_a_share(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JOBAGENT_SCREEN_RELEVANCE_WEIGHT", value)

    with pytest.raises(SettingsError, match="JOBAGENT_SCREEN_RELEVANCE_WEIGHT"):
        load_settings()
