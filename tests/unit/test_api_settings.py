# ruff: noqa: E501  (long assertions and section rules read best on one line)
import pytest

from jobagent.api.auth import check_token
from jobagent.settings import SettingsError, load_settings

DB = "postgresql+psycopg://u:p@db:5432/x"
GOOD = "0123456789abcdef0123"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", DB)
    for name in ("JOBAGENT_AUTH_MODE", "JOBAGENT_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def test_no_token_is_needed_without_token_mode():
    settings = load_settings()

    assert settings.auth_mode == "none" and settings.api_token is None


def test_token_mode_requires_a_token(monkeypatch):
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "token")

    with pytest.raises(
        SettingsError, match="JOBAGENT_API_TOKEN: is required when JOBAGENT_AUTH_MODE=token"
    ):
        load_settings()


@pytest.mark.parametrize("value", ["", "   ", "short", "0123456789abcde"])
def test_token_mode_refuses_missing_blank_or_short_tokens(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "token")
    monkeypatch.setenv("JOBAGENT_API_TOKEN", value)

    with pytest.raises(SettingsError, match="JOBAGENT_API_TOKEN") as caught:
        load_settings()

    assert value.strip() == "" or value not in str(caught.value)  # the token is never echoed


def test_a_good_token_is_kept_secret(monkeypatch):
    monkeypatch.setenv("JOBAGENT_AUTH_MODE", "token")
    monkeypatch.setenv("JOBAGENT_API_TOKEN", GOOD)

    settings = load_settings()

    assert settings.api_token.get_secret_value() == GOOD
    assert GOOD not in repr(settings) and GOOD not in settings.model_dump_json()


def test_a_token_without_token_mode_is_ignored_but_still_hidden(monkeypatch):
    monkeypatch.setenv("JOBAGENT_API_TOKEN", GOOD)

    settings = load_settings()

    assert settings.auth_mode == "none" and GOOD not in repr(settings)


@pytest.mark.parametrize(
    ("header", "ok"),
    [
        (f"Bearer {GOOD}", True),
        (f"bearer {GOOD}", True),
        (f"BEARER {GOOD}", True),
        (f"Bearer {GOOD} ", True),
        (None, False),
        ("", False),
        (f"Bearer {GOOD}x", False),
        (f"Basic {GOOD}", False),
        (GOOD, False),
        ("Bearer", False),
        ("Bearer ", False),
    ],
)
def test_check_token(header, ok):
    assert check_token(header, GOOD) is ok
