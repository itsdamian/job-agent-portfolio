"""Schema constraints on a migrated database. Every test runs in a rolled-back transaction."""

import itertools
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

pytestmark = pytest.mark.integration

# Spec section 3 (plus plan additions); written out independently of the migration.
ENUMS: dict[tuple[str, str], tuple[str, ...]] = {
    ("experience_item", "kind"): (
        "role",
        "achievement",
        "project",
        "skill",
        "education",
        "certification",
    ),
    ("experience_item", "status"): ("done", "in_progress"),
    ("experience_item", "visibility"): ("public", "private"),
    ("job_preference", "remote_preference"): ("any", "remote", "hybrid", "onsite"),
    ("job_preference", "salary_period"): ("hour", "month", "year"),
    ("alert_email", "parse_status"): ("parsed", "partial", "failed"),
    ("job_posting", "jd_status"): ("snippet_only", "full"),
    ("job_posting", "triage_status"): ("new", "seen", "shortlisted", "dismissed"),
    ("job_posting", "jd_parse_status"): ("pending", "parsed", "needs_review"),
    ("job_requirement", "type"): ("hard", "preferred"),
    ("job_requirement", "category"): (
        "language",
        "framework",
        "years",
        "domain",
        "location",
        "visa",
        "soft_skill",
    ),
    ("fit_assessment", "recommendation"): ("apply", "apply_as_practice", "skip"),
    ("fit_assessment", "career_window"): ("recent_only", "full_history"),
    ("requirement_match", "verdict"): ("met", "partial", "gap"),
    ("resume_version", "career_window"): ("recent_only", "full_history"),
    ("resume_version", "status"): ("draft", "approved"),
    ("prepare_run", "status"): ("pending", "running", "ok", "skipped", "failed", "needs_input"),
    ("prepare_run", "step"): ("parse", "assess", "resume"),
    ("application", "status"): ("preparing", "applied", "interviewing", "closed"),
    ("application", "result"): ("no_response", "hr_call", "interview", "offer", "rejected"),
    ("ingest_run", "status"): ("running", "succeeded", "failed"),
    ("ingest_run", "trigger"): ("scheduled", "manual"),
    ("llm_call", "status"): ("ok", "failed"),
}

_counter = itertools.count()

# Fixed run times far from "today" in both directions of a test run.
RUN_STARTED_AT = "2000-01-01T06:00:00+00:00"
RUN_FINISHED_AT = "2000-01-01T06:35:00+00:00"


@pytest.fixture
def conn(migrated_db_url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_db_url) as connection:
        # Without an outer transaction, conn.transaction() would COMMIT; with it, each
        # nested conn.transaction() is a savepoint and everything is discarded at the end.
        with connection.transaction(force_rollback=True):
            yield connection


def insert(conn: psycopg.Connection, table: str, **values: Any) -> Any:
    """Insert a valid row (defaults + overrides), creating parent rows as needed."""
    n = next(_counter)
    if table in {"job_screening", "job_requirement", "fit_assessment", "resume_version"}:
        values.setdefault("posting_id", insert(conn, "job_posting"))
    if table in {"application", "prepare_run"}:
        values.setdefault("posting_id", insert(conn, "job_posting"))
    if table == "requirement_match":
        values.setdefault("assessment_id", insert(conn, "fit_assessment"))
        values.setdefault("requirement_id", insert(conn, "job_requirement"))
    defaults: dict[str, dict[str, Any]] = {
        "experience_item": {
            "id": f"demo-item-{n:03d}",
            "kind": "achievement",
            "text": "Built a demo service.",
            "content_hash": "hash",
        },
        "job_preference": {"id": 1},
        # Explicit times: started_at must never fall back to now(), or the CHECK
        # finished_at >= started_at depends on when the tests run.
        "ingest_run": {"trigger": "manual", "started_at": RUN_STARTED_AT},
        "alert_email": {
            "gmail_message_id": f"msg-{n}",
            "source": "linkedin",
            "received_at": "2026-10-13T06:00:00+08:00",
            "parse_status": "parsed",
            "parser_version": "linkedin-1",
        },
        "job_posting": {
            "source": "linkedin",
            "source_job_id": f"job-{n}",
            "company": "Acme",
            "title": "Backend Engineer",
            "dedupe_key": "acme|backend engineer",
        },
        "job_screening": {"score": 50, "hard_filter_passed": True, "screen_version": "s1"},
        "job_requirement": {
            "text": "Python",
            "source_span": "Python",
            "type": "hard",
            "category": "language",
        },
        "fit_assessment": {
            "overall_score": 60,
            "recommendation": "apply",
            "recruiter_summary": "Solid backend match.",
            "career_window": "recent_only",
            "recent_years": 2,
            "total_years": 5,
            "model": "fake-model",
            "prompt_version": "abc123",
        },
        "requirement_match": {"verdict": "met", "evidence_item_ids": ["demo-item"], "reason": "r"},
        "resume_version": {"career_window": "recent_only"},
        "application": {},
        "prepare_run": {"run_id": 1, "step": "parse"},
        "rule": {"id": f"rule-{n}", "description": "No em dash.", "check_fn": "no_em_dash"},
        "llm_call": {
            "purpose": "screen",
            "model": "fake-model",
            "input_tokens": 100,
            "output_tokens": 20,
            "cost_usd": "0.001000",
            "status": "ok",
        },
    }
    row = {**defaults[table], **values}
    row = {k: Jsonb(v) if isinstance(v, dict) else v for k, v in row.items()}
    if table == "ingest_run" and row.get("status", "running") != "running":
        row.setdefault("finished_at", RUN_FINISHED_AT)
    cols = ", ".join(row)
    params = ", ".join(f"%({k})s" for k in row)
    sql = f"INSERT INTO {table} ({cols}) VALUES ({params}) RETURNING id"
    return conn.execute(sql, row).fetchone()[0]


def assert_rejected(conn: psycopg.Connection, constraint: str, table: str, **values: Any) -> None:
    with pytest.raises(psycopg.errors.IntegrityError) as exc_info:
        with conn.transaction():
            insert(conn, table, **values)
    assert exc_info.value.diag.constraint_name == constraint


def assert_accepted(conn: psycopg.Connection, table: str, **values: Any) -> None:
    with conn.transaction():
        insert(conn, table, **values)


ENUM_VALUE_CASES = [(t, c, v) for (t, c), values in ENUMS.items() for v in values]


@pytest.mark.parametrize(("table", "column", "value"), ENUM_VALUE_CASES)
def test_every_allowed_enum_value_is_accepted(conn, table, column, value):
    extra = {"jd_text": "Full JD."} if (column, value) == ("jd_status", "full") else {}
    if column == "jd_parse_status" and value != "pending":
        extra = {"jd_status": "full", "jd_text": "Full JD."}
    if column == "salary_period":
        extra = {"min_salary": 60000, "salary_currency": "TWD"}
    assert_accepted(conn, table, **{column: value}, **extra)


@pytest.mark.parametrize(("table", "column"), list(ENUMS))
@pytest.mark.parametrize("bad", ["bogus", "", "UPPER"])
def test_invalid_enum_value_is_rejected_by_check(conn, table, column, bad):
    value = ENUMS[(table, column)][0].upper() if bad == "UPPER" else bad
    extra = {"min_salary": 60000, "salary_currency": "TWD"} if column == "salary_period" else {}
    assert_rejected(conn, f"ck_{table}_{column}", table, **{column: value}, **extra)


def test_every_enum_check_in_the_database_is_tested(conn):
    rows = conn.execute(
        "SELECT conname FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
        "WHERE n.nspname = 'public' AND contype = 'c' "
        "AND pg_get_constraintdef(c.oid) LIKE '%= ANY (ARRAY[%'"
    ).fetchall()
    in_db = {r[0] for r in rows}

    assert in_db == {f"ck_{t}_{c}" for t, c in ENUMS}


def test_application_result_may_be_null(conn):
    assert_accepted(conn, "application", result=None)


@pytest.mark.parametrize(
    ("table", "column", "constraint"),
    [
        ("job_screening", "score", "ck_job_screening_score_range"),
        ("fit_assessment", "overall_score", "ck_fit_assessment_overall_score_range"),
    ],
)
def test_scores_are_bounded_0_to_100(conn, table, column, constraint):
    assert_accepted(conn, table, **{column: 0})
    assert_accepted(conn, table, **{column: 100})
    assert_rejected(conn, constraint, table, **{column: -1})
    assert_rejected(conn, constraint, table, **{column: 101})


@pytest.mark.parametrize("verdict", ["met", "partial"])
def test_met_and_partial_require_evidence(conn, verdict):
    assert_rejected(
        conn,
        "ck_requirement_match_evidence_required",
        "requirement_match",
        verdict=verdict,
        evidence_item_ids=[],
    )


def test_gap_may_have_no_evidence(conn):
    assert_accepted(conn, "requirement_match", verdict="gap", evidence_item_ids=[])


def test_job_preference_is_a_single_row(conn):
    assert_accepted(conn, "job_preference")
    assert_rejected(conn, "ck_job_preference_single_row", "job_preference", id=2)


def test_job_preference_hard_filters_must_name_known_fields(conn):
    assert_accepted(conn, "job_preference", hard_filters=["exclude_keywords", "min_salary"])
    assert_rejected(
        conn,
        "ck_job_preference_hard_filters_valid",
        "job_preference",
        hard_filters=["exclude_keywords", "favorite_color"],
    )


def test_full_jd_requires_text(conn):
    assert_rejected(conn, "ck_job_posting_full_jd_has_text", "job_posting", jd_status="full")
    assert_rejected(
        conn, "ck_job_posting_full_jd_has_text", "job_posting", jd_status="full", jd_text=""
    )
    assert_accepted(conn, "job_posting", jd_status="full", jd_text="We need Python.")


def test_source_job_id_is_unique_per_source(conn):
    assert_accepted(conn, "job_posting", source="linkedin", source_job_id="42")
    assert_accepted(conn, "job_posting", source="indeed", source_job_id="42")
    assert_rejected(
        conn, "uq_job_posting_source_job", "job_posting", source="linkedin", source_job_id="42"
    )


def test_postings_without_source_job_id_do_not_collide(conn):
    assert_accepted(conn, "job_posting", source="manual", source_job_id=None)
    assert_accepted(conn, "job_posting", source="manual", source_job_id=None)


def test_gmail_message_id_is_unique(conn):
    assert_accepted(conn, "alert_email", gmail_message_id="abc")
    assert_rejected(conn, "alert_email_gmail_message_id_key", "alert_email", gmail_message_id="abc")


def test_experience_period_must_be_ordered(conn):
    assert_accepted(conn, "experience_item", period_start="2024-01-01", period_end="2024-01-01")
    assert_accepted(conn, "experience_item", period_start="2024-01-01", period_end=None)
    assert_rejected(
        conn,
        "ck_experience_item_period_order",
        "experience_item",
        period_start="2024-02-01",
        period_end="2024-01-01",
    )


def test_experience_metrics_must_be_an_object(conn):
    assert_accepted(conn, "experience_item", metrics={"latency_ms": [300, 25]})
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():
            conn.execute(
                "INSERT INTO experience_item (id, kind, text, content_hash, metrics) "
                "VALUES ('x-1', 'skill', 't', 'h', '[1, 2]'::jsonb)"
            )


def test_ingest_run_finished_at_matches_status(conn):
    assert_accepted(conn, "ingest_run", status="running")
    assert_rejected(
        conn,
        "ck_ingest_run_finished_iff_not_running",
        "ingest_run",
        status="succeeded",
        finished_at=None,
    )
    assert_rejected(
        conn,
        "ck_ingest_run_finished_after_start",
        "ingest_run",
        status="failed",
        started_at="2026-10-13T07:00:00+08:00",
        finished_at="2026-10-13T06:00:00+08:00",
    )
    assert_rejected(conn, "ck_ingest_run_counts_nonneg", "ingest_run", new_jobs=-1)


def test_assessment_years_must_be_consistent(conn):
    assert_rejected(
        conn,
        "ck_fit_assessment_years_consistent",
        "fit_assessment",
        recent_years=6,
        total_years=5,
    )


def test_embedding_has_1024_dimensions(conn):
    vector = "[" + ",".join(["0.1"] * 1024) + "]"
    assert_accepted(conn, "experience_item", embedding=vector)
    with pytest.raises(psycopg.errors.DataException):
        with conn.transaction():
            insert(conn, "experience_item", embedding="[0.1,0.2,0.3]")


def test_deleting_posting_cascades_to_dependents(conn):
    posting = insert(conn, "job_posting")
    insert(conn, "job_screening", posting_id=posting)
    insert(conn, "job_requirement", posting_id=posting)

    conn.execute("DELETE FROM job_posting WHERE id = %s", (posting,))

    for table in ("job_screening", "job_requirement"):
        count = conn.execute(
            f"SELECT count(*) FROM {table} WHERE posting_id = %s", (posting,)
        ).fetchone()[0]
        assert count == 0


@pytest.mark.parametrize(
    ("column", "bad", "constraint"),
    [
        ("input_tokens", -1, "ck_llm_call_tokens_nonneg"),
        ("output_tokens", -1, "ck_llm_call_tokens_nonneg"),
        ("cost_usd", "-0.000001", "ck_llm_call_cost_nonneg"),
    ],
)
def test_llm_call_numbers_cannot_be_negative(conn, column, bad, constraint):
    assert_rejected(conn, constraint, "llm_call", **{column: bad})


def test_llm_call_may_have_no_posting_or_prompt_label(conn):
    assert_accepted(conn, "llm_call", posting_id=None, prompt_label=None)


def test_deleting_a_posting_keeps_its_spend_history(conn):
    posting = insert(conn, "job_posting")
    call = insert(conn, "llm_call", posting_id=posting)

    conn.execute("DELETE FROM job_posting WHERE id = %s", (posting,))

    assert conn.execute("SELECT posting_id FROM llm_call WHERE id = %s", (call,)).fetchone() == (
        None,
    )


def test_indexes_from_plan_exist(conn):
    rows = conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
    ).fetchall()
    defs = dict(rows)

    assert (
        "gin (to_tsvector('simple'::regconfig, search_text))"
        in defs["ix_experience_item_search_text"]
    )
    assert (
        "hnsw (((embedding)::vector(1024)) vector_cosine_ops)"
        in defs["ix_experience_item_embedding"]
    )
    assert "(dedupe_key)" in defs["ix_job_posting_dedupe_key"]
    assert "UNIQUE" in defs["uq_job_posting_source_job"]
    assert "(source, source_job_id)" in defs["uq_job_posting_source_job"]
    assert "graph_thread_id" in defs["ix_resume_version_graph_thread_id"]
    assert "(at)" in defs["ix_llm_call_at"]


def test_full_text_and_vector_queries_run(conn):
    near = "[" + ",".join(["1"] + ["0"] * 1023) + "]"
    far = "[" + ",".join(["0", "1"] + ["0"] * 1022) + "]"
    insert(conn, "experience_item", id="kafka-01", search_text="kafka 非同步 佇列", embedding=near)
    insert(conn, "experience_item", id="react-01", search_text="react typescript", embedding=far)

    fts = conn.execute(
        "SELECT id FROM experience_item "
        "WHERE to_tsvector('simple', search_text) @@ plainto_tsquery('simple', %s)",
        ("佇列",),
    ).fetchall()
    nearest = conn.execute(
        "SELECT id FROM experience_item WHERE embedding IS NOT NULL "
        "ORDER BY embedding <=> %s::vector LIMIT 1",
        (near,),
    ).fetchone()

    assert [r[0] for r in fts] == ["kafka-01"]
    assert nearest[0] == "kafka-01"


@pytest.mark.parametrize(
    "values",
    [
        {"min_salary": 60000},
        {"min_salary": 60000, "salary_currency": "TWD"},
        {"salary_currency": "TWD", "salary_period": "month"},
        {"salary_period": "year"},
    ],
)
def test_salary_fields_are_set_together(conn, values):
    assert_rejected(conn, "ck_job_preference_salary_complete", "job_preference", **values)


def test_complete_salary_accepted(conn):
    assert_accepted(
        conn, "job_preference", min_salary=60000, salary_currency="TWD", salary_period="month"
    )


@pytest.mark.parametrize("currency", ["twd", "TW", "TWDX", "NT$"])
def test_salary_currency_must_be_iso_code(conn, currency):
    assert_rejected(
        conn,
        "ck_job_preference_salary_currency_code",
        "job_preference",
        min_salary=1,
        salary_currency=currency,
        salary_period="month",
    )


def test_ingest_run_helper_does_not_depend_on_the_current_time(conn):
    # Regression (Task 5c): a hard-coded finished_at against started_at = now() made the
    # finished_after_start check fail after 06:35 Taipei time.
    run_id = insert(conn, "ingest_run", status="succeeded")

    started, finished, db_now = conn.execute(
        "SELECT started_at, finished_at, now() FROM ingest_run WHERE id = %s", (run_id,)
    ).fetchone()
    assert started == datetime(2000, 1, 1, 6, 0, tzinfo=UTC)
    assert finished > started
    assert started < db_now  # true whatever the date the suite runs on


def test_ingest_run_times_far_in_the_future_are_accepted(conn):
    assert_accepted(
        conn,
        "ingest_run",
        status="succeeded",
        started_at="2099-12-31T23:00:00+00:00",
        finished_at="2099-12-31T23:59:00+00:00",
    )


def test_parse_status_beyond_pending_needs_a_full_jd(conn):
    for status in ("parsed", "needs_review"):
        assert_rejected(
            conn,
            "ck_job_posting_parsed_has_full_jd",
            "job_posting",
            jd_parse_status=status,
            jd_status="snippet_only",
        )


def test_parse_issues_must_be_a_json_array(conn):
    assert_accepted(conn, "job_posting", jd_parse_issues=Jsonb([{"reason": "x"}]))
    assert_rejected(
        conn, "ck_job_posting_jd_parse_issues_array", "job_posting", jd_parse_issues=Jsonb({"a": 1})
    )
    assert_rejected(
        conn, "ck_job_posting_jd_parse_issues_array", "job_posting", jd_parse_issues=Jsonb("text")
    )
