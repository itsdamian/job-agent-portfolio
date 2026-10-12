import pytest

from jobagent.storage.db import InvalidDatabaseURLError, to_sqlalchemy_url
from jobagent.storage.migrate import MIGRATIONS_DIR, alembic_config


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://u:p@db:5432/x", "postgresql+psycopg://u:p@db:5432/x"),
        ("postgres://u:p@db:5432/x", "postgresql+psycopg://u:p@db:5432/x"),
        ("postgresql+psycopg://u:p@db:5432/x", "postgresql+psycopg://u:p@db:5432/x"),
        ("postgresql://u:p%40ss@db/x", "postgresql+psycopg://u:p%40ss@db/x"),
    ],
)
def test_converts_to_psycopg_url(url, expected):
    assert to_sqlalchemy_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "mysql://u:secretpw@db/x",
        "postgresql+psycopg2://u:secretpw@db/x",
        "sqlite:///x.db",
        "u:secretpw@db/x",
        "",
    ],
)
def test_rejects_non_psycopg_postgres_urls_without_echoing_them(url):
    with pytest.raises(InvalidDatabaseURLError) as exc_info:
        to_sqlalchemy_url(url)

    assert "secretpw" not in str(exc_info.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:se:cr@t@db:5432/x",  # unencoded '@' would silently become the host
        "postgresql://u:se:cr@t/w:rd@db:5432/x",  # unencoded '@' and '/' shift into database
        "postgresql://u:secret@db:notaport/x",
    ],
)
def test_rejects_malformed_url_without_echoing_password(url):
    with pytest.raises(InvalidDatabaseURLError, match="percent-encoded") as exc_info:
        to_sqlalchemy_url(url)

    assert "se:cr" not in str(exc_info.value)
    assert "secret" not in str(exc_info.value)


def test_alembic_config_keeps_percent_encoded_password_intact():
    url = "postgresql://u:p%25w%40rd@db:5432/x"

    config = alembic_config(url)

    assert config.attributes["sqlalchemy_url"] == "postgresql+psycopg://u:p%25w%40rd@db:5432/x"
    assert config.get_main_option("sqlalchemy.url") is None
    assert config.get_main_option("script_location") == str(MIGRATIONS_DIR)


def test_migrations_are_packaged_inside_jobagent():
    assert (MIGRATIONS_DIR / "env.py").is_file()
    assert MIGRATIONS_DIR.parent.name == "storage"
    assert any(MIGRATIONS_DIR.glob("versions/0001_*.py"))
