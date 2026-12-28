import psycopg
import pytest
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.services import database
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

HEAD = "0012"

TABLES = {
    "experience_item",
    "job_preference",
    "alert_email",
    "embedding_meta",
    "job_posting",
    "job_screening",
    "job_requirement",
    "fit_assessment",
    "requirement_match",
    "resume_version",
    "application",
    "rule",
    "ingest_run",
    "llm_call",
    "budget_reservation",
    "prepare_run",
}


def public_tables(url: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
    return {r[0] for r in rows} - {"alembic_version"}


def has_vector_extension(url: str) -> bool:
    with psycopg.connect(url) as conn:
        return conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()


def test_upgrade_downgrade_upgrade(empty_db_url):
    assert database.current_revision(empty_db_url) is None

    database.upgrade(url=empty_db_url)
    assert database.current_revision(empty_db_url) == HEAD
    assert public_tables(empty_db_url) == TABLES
    assert has_vector_extension(empty_db_url)

    database.downgrade("base", url=empty_db_url)
    assert database.current_revision(empty_db_url) is None
    assert public_tables(empty_db_url) == set()

    database.upgrade(url=empty_db_url)
    assert database.current_revision(empty_db_url) == HEAD
    assert public_tables(empty_db_url) == TABLES


def test_upgrade_is_idempotent(empty_db_url):
    database.upgrade(url=empty_db_url)
    database.upgrade(url=empty_db_url)

    assert database.current_revision(empty_db_url) == HEAD


def test_lg_schema_is_not_created_here(empty_db_url):
    database.upgrade(url=empty_db_url)

    with psycopg.connect(empty_db_url) as conn:
        row = conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'lg'").fetchone()
    assert row is None


def test_cli_round_trip(empty_db_url, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", empty_db_url)
    runner = CliRunner()

    up = runner.invoke(app, ["db", "upgrade"])
    assert up.exit_code == 0, up.output
    assert f"Database at revision {HEAD}" in up.output

    assert runner.invoke(app, ["db", "current"]).output.strip() == HEAD

    down = runner.invoke(app, ["db", "downgrade", "base"])
    assert down.exit_code == 0, down.output
    assert "Database at revision base" in down.output

    up_again = runner.invoke(app, ["db", "upgrade"])
    assert up_again.exit_code == 0, up_again.output
    assert public_tables(empty_db_url) == TABLES


def test_percent_encoded_password_survives_alembic_config(postgres_admin_url):
    # '%' would break ConfigParser interpolation if the URL went through sqlalchemy.url.
    password = "p%ss@w:rd"
    with psycopg.connect(postgres_admin_url, autocommit=True) as conn:
        conn.execute(f"CREATE ROLE pct_user LOGIN PASSWORD '{password}'")
    admin_db = create_database(postgres_admin_url)
    url = make_url(admin_db).set(username="pct_user", password=password)
    url_str = url.render_as_string(hide_password=False)
    assert "%25" in url_str and "%40" in url_str
    with psycopg.connect(admin_db, autocommit=True) as conn:
        conn.execute("GRANT ALL ON SCHEMA public TO pct_user")
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

    database.upgrade(url=url_str)

    assert database.current_revision(url_str) == HEAD


def test_step_down_to_0001_and_back(empty_db_url):
    database.upgrade(url=empty_db_url)

    database.downgrade("0001", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        columns = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'job_preference'"
            )
        }
    assert "salary_period" not in columns
    assert database.current_revision(empty_db_url) == "0001"

    database.upgrade(url=empty_db_url)
    assert database.current_revision(empty_db_url) == HEAD


def _salary_row(url: str):
    with psycopg.connect(url) as conn:
        return conn.execute(
            "SELECT min_salary, salary_currency, salary_period FROM job_preference WHERE id = 1"
        ).fetchone()


def test_round_trip_with_salary_data(empty_db_url):
    database.upgrade(url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        conn.execute(
            "INSERT INTO job_preference (id, min_salary, salary_currency, salary_period) "
            "VALUES (1, 90000, 'TWD', 'month')"
        )

    database.downgrade("0001", url=empty_db_url)
    database.upgrade(url=empty_db_url)

    assert database.current_revision(empty_db_url) == HEAD
    assert _salary_row(empty_db_url) == (90000, "TWD", "month")


@pytest.mark.parametrize(
    ("amount", "currency", "expected"),
    [
        (90000, None, (90000, "TWD", "month")),
        (90000, "twd", (90000, "TWD", "month")),
        (90000, " usd ", (90000, "USD", "month")),
        (90000, "NT$", (90000, "TWD", "month")),
        (None, "TWD", (None, None, None)),
        (None, None, (None, None, None)),
    ],
)
def test_upgrade_repairs_incomplete_0001_salary_rows(empty_db_url, amount, currency, expected):
    database.upgrade("0001", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        conn.execute(
            "INSERT INTO job_preference (id, min_salary, salary_currency) VALUES (1, %s, %s)",
            (amount, currency),
        )

    database.upgrade(url=empty_db_url)

    assert database.current_revision(empty_db_url) == HEAD
    assert _salary_row(empty_db_url) == expected


def _posting_columns(url: str) -> dict[str, tuple[str, str]]:
    with psycopg.connect(url) as conn:
        return {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'job_posting'"
            )
        }


def test_0003_adds_the_parse_columns_with_defaults_and_drops_them_again(empty_db_url):
    database.upgrade("0002", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual', 'Acme', 'Engineer', 'k')"
        )

    database.upgrade(url=empty_db_url)

    columns = _posting_columns(empty_db_url)
    assert columns["jd_parse_status"][0] == "NO"
    assert columns["jd_parse_issues"][0] == "NO"
    with psycopg.connect(empty_db_url) as conn:
        row = conn.execute("SELECT jd_parse_status, jd_parse_issues FROM job_posting").fetchone()
    assert row == ("pending", [])  # rows from before 0003 start out pending

    database.downgrade("0002", url=empty_db_url)
    columns = _posting_columns(empty_db_url)
    assert "jd_parse_status" not in columns and "jd_parse_issues" not in columns
    database.upgrade(url=empty_db_url)
    assert database.current_revision(empty_db_url) == HEAD


def test_0003_round_trip_loses_nothing_else(empty_db_url):
    database.upgrade(url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key, jd_text, jd_status) "
            "VALUES ('manual', 'Acme', 'Engineer', 'k', 'Full JD.', 'full')"
        )

    database.downgrade("0002", url=empty_db_url)
    database.upgrade(url=empty_db_url)

    with psycopg.connect(empty_db_url) as conn:
        assert conn.execute(
            "SELECT jd_text, jd_status, jd_parse_status FROM job_posting"
        ).fetchone() == (
            "Full JD.",
            "full",
            "pending",
        )


def test_0004_adds_counts_toward_tenure_defaulting_to_true_and_drops_it_again(empty_db_url):
    database.upgrade("0003", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        conn.execute(
            "INSERT INTO experience_item (id, kind, org, period_start, text, tags, content_hash) "
            "VALUES ('old-role', 'role', 'Acme', '2020-01-01', 'Engineer.', ARRAY['python'], 'h')"
        )

    database.upgrade(url=empty_db_url)

    with psycopg.connect(empty_db_url) as conn:
        assert conn.execute("SELECT counts_toward_tenure FROM experience_item").fetchone() == (
            True,
        )  # rows from before 0004 keep counting
        conn.execute(
            "UPDATE experience_item SET counts_toward_tenure = false"
        )  # a role may opt out

    database.downgrade("0003", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        columns = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'experience_item'"
            )
        }
    assert "counts_toward_tenure" not in columns
    database.upgrade(url=empty_db_url)
    assert database.current_revision(empty_db_url) == HEAD


def test_0004_refuses_the_flag_on_anything_but_a_role(empty_db_url):
    database.upgrade(url=empty_db_url)

    with psycopg.connect(empty_db_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO experience_item (id, kind, org, text, tags, content_hash, "
            "counts_toward_tenure) VALUES ('a-skill', 'skill', NULL, 'x', ARRAY['go'], 'h', false)"
        )


def test_0006_marks_existing_assessments_as_made_with_private_items_and_drops_it_again(
    empty_db_url,
):
    """Rows from before 0006 may have been made either way, so demo mode must hide them."""
    database.upgrade("0005", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        posting = conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual', 'Acme', 'Engineer', 'acme|engineer') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
            "recruiter_summary, career_window, recent_years, total_years, model, "
            "prompt_version) VALUES (%s, 70, 'apply', 's', 'recent_only', 2, 5, 'm', 'p')",
            (posting,),
        )

    database.upgrade(url=empty_db_url)

    with psycopg.connect(empty_db_url) as conn:
        assert conn.execute("SELECT used_private FROM fit_assessment").fetchone() == (True,)

    database.downgrade("0005", url=empty_db_url)
    with psycopg.connect(empty_db_url) as conn:
        columns = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'fit_assessment'"
            )
        }
    assert "used_private" not in columns
    database.upgrade(url=empty_db_url)
    assert database.current_revision(empty_db_url) == HEAD
