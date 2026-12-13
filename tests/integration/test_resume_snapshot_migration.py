"""Migration 0009: approved resume rows are immutable in the database itself (P4-4).

The checks go through plain SQL, bypassing every repository, because the promise is that nothing
can change a snapshot once it is approved, whoever writes the statement.
"""

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from jobagent.services import database
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE resume_version DISABLE TRIGGER USER"))
        conn.execute(text("TRUNCATE job_posting CASCADE"))
        conn.execute(text("ALTER TABLE resume_version ENABLE TRIGGER USER"))
    engine.dispose()


def posting(conn) -> int:
    return conn.execute(
        text(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual', 'A', 'B', 'a|b') RETURNING id"
        )
    ).scalar_one()


def draft(conn, posting_id: int) -> int:
    return conn.execute(
        text(
            "INSERT INTO resume_version (posting_id, career_window, bullets) "
            "VALUES (:p, 'recent_only', '[]') RETURNING id"
        ),
        {"p": posting_id},
    ).scalar_one()


APPROVE = (
    "UPDATE resume_version SET status = 'approved', approved_at = now(), content = '{}', "
    "source_record = '{}', pdf_path = 'snapshots/1/r.pdf', docx_key = 'snapshots/1/r.docx', "
    "pdf_sha256 = 'a', docx_sha256 = 'b' WHERE id = :i"
)


@pytest.fixture
def approved(engine):
    with engine.begin() as conn:
        rid = draft(conn, posting(conn))
        conn.execute(text(APPROVE), {"i": rid})
    return rid


def test_a_new_row_is_a_draft_with_zero_cost(engine):
    with engine.begin() as conn:
        rid = draft(conn, posting(conn))
        row = conn.execute(
            text("SELECT status, cost_usd, content FROM resume_version WHERE id = :i"), {"i": rid}
        ).one()
    assert row.status == "draft" and row.cost_usd == 0 and row.content is None


def test_a_draft_can_be_edited_and_deleted(engine):
    with engine.begin() as conn:
        rid = draft(conn, posting(conn))
        conn.execute(text("UPDATE resume_version SET bullets = '[1]' WHERE id = :i"), {"i": rid})
        conn.execute(text("DELETE FROM resume_version WHERE id = :i"), {"i": rid})
        assert conn.execute(text("SELECT count(*) FROM resume_version")).scalar_one() == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE resume_version SET bullets = '[]' WHERE id = :i",
        "UPDATE resume_version SET status = 'draft' WHERE id = :i",
        "UPDATE resume_version SET pdf_sha256 = 'tampered' WHERE id = :i",
        "UPDATE resume_version SET cost_usd = 0 WHERE id = :i",
        "UPDATE resume_version SET status = 'approved' WHERE id = :i",  # even a no-op write
        "DELETE FROM resume_version WHERE id = :i",
    ],
)
def test_an_approved_row_refuses_update_and_delete(engine, approved, statement):
    with pytest.raises(DBAPIError) as caught, engine.begin() as conn:
        conn.execute(text(statement), {"i": approved})
    assert "approved snapshot" in str(caught.value)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, pdf_sha256 FROM resume_version WHERE id = :i"), {"i": approved}
        ).one()
    assert (row.status, row.pdf_sha256) == ("approved", "a")


def test_the_refusal_holds_for_a_connection_that_never_saw_the_application(db_url, approved):
    with psycopg.connect(db_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute("DELETE FROM resume_version")


def test_deleting_the_posting_cannot_remove_an_approved_snapshot(engine, approved):
    with pytest.raises(DBAPIError), engine.begin() as conn:
        conn.execute(text("DELETE FROM job_posting"))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM resume_version")).scalar_one() == 1


def test_another_snapshot_can_be_added_for_the_same_posting(engine, approved):
    with engine.begin() as conn:
        pid = conn.execute(text("SELECT posting_id FROM resume_version")).scalar_one()
        second = draft(conn, pid)
        conn.execute(text(APPROVE), {"i": second})
        assert conn.execute(text("SELECT count(*) FROM resume_version")).scalar_one() == 2


@pytest.mark.parametrize(
    "missing", ["content", "approved_at", "pdf_path", "docx_key", "pdf_sha256", "docx_sha256"]
)
def test_an_approved_snapshot_must_be_complete(engine, missing):
    with engine.begin() as conn:
        rid = draft(conn, posting(conn))
    assignments = [a.strip() for a in APPROVE.split("SET")[1].split("WHERE")[0].split(", ")]
    assignments = [a for a in assignments if not a.startswith(missing + " ")]
    statement = (
        "UPDATE resume_version SET " + ", ".join(assignments) + f", {missing} = NULL WHERE id = :i"
    )
    with pytest.raises(DBAPIError) as caught, engine.begin() as conn:
        conn.execute(text(statement), {"i": rid})
    # the trigger names it first; the CHECK is the second line of defence
    assert "without its record" in str(caught.value)


def test_only_known_statuses_are_allowed(engine):
    with pytest.raises(IntegrityError) as caught, engine.begin() as conn:
        rid = draft(conn, posting(conn))
        conn.execute(text("UPDATE resume_version SET status = 'maybe' WHERE id = :i"), {"i": rid})
    assert "ck_resume_version_status" in str(caught.value)


def test_a_negative_cost_is_refused(engine):
    with pytest.raises(IntegrityError) as caught, engine.begin() as conn:
        rid = draft(conn, posting(conn))
        conn.execute(text("UPDATE resume_version SET cost_usd = -1 WHERE id = :i"), {"i": rid})
    assert "ck_resume_version_cost_nonneg" in str(caught.value)


def test_upgrade_keeps_old_approved_rows_and_downgrade_removes_the_guard(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade(url=url, revision="0008")
    with psycopg.connect(url, autocommit=True) as conn:
        pid = conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual','A','B','a|b') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO resume_version (posting_id, career_window, bullets, approved_at) "
            "VALUES (%s, 'recent_only', '[]', now())",
            (pid,),
        )
    database.upgrade(url=url)
    with psycopg.connect(url, autocommit=True) as conn:
        assert conn.execute("SELECT status FROM resume_version").fetchone()[0] == "approved"
        with pytest.raises(psycopg.errors.RestrictViolation):
            conn.execute("DELETE FROM resume_version")
    database.downgrade(url=url, revision="0008")
    with psycopg.connect(url, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM resume_version").fetchone()[0] == 1
        conn.execute("DELETE FROM resume_version")  # the guard is gone
        cols = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'resume_version'"
            )
        }
    assert "status" not in cols and "source_record" not in cols


def test_truncate_cannot_remove_approved_snapshots(engine, approved):
    for statement in ("TRUNCATE resume_version CASCADE", "TRUNCATE job_posting CASCADE"):
        with pytest.raises(DBAPIError) as caught, engine.begin() as conn:
            conn.execute(text(statement))
        assert "cannot be truncated" in str(caught.value)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM resume_version")).scalar_one() == 1


def test_truncate_is_fine_while_only_drafts_exist(engine):
    with engine.begin() as conn:
        draft(conn, posting(conn))
        conn.execute(text("TRUNCATE resume_version CASCADE"))


def test_a_draft_cannot_be_flipped_to_approved_without_a_snapshot_record(engine):
    with engine.begin() as conn:
        rid = draft(conn, posting(conn))
    with pytest.raises(DBAPIError) as caught, engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE resume_version SET status = 'approved', approved_at = now() WHERE id = :i"
            ),
            {"i": rid},
        )
    assert "without its record" in str(caught.value)
