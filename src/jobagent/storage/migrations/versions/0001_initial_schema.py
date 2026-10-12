"""Initial schema: spec section 3 tables plus the plan's additions.

Enums are CHECK constraints (not native PostgreSQL enums) so new values only need a
constraint swap. The LangGraph checkpoint tables live in schema ``lg`` and are managed by
langgraph-checkpoint-postgres, not here.

Revision ID: 0001
Revises:
Create Date: 2026-10-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBEDDING_DIM = 1024

# Allowed values per enum column; tests import these to cover every value.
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
    ("alert_email", "parse_status"): ("parsed", "partial", "failed"),
    ("job_posting", "jd_status"): ("snippet_only", "full"),
    ("job_posting", "triage_status"): ("new", "seen", "shortlisted", "dismissed"),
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
    ("application", "status"): ("preparing", "applied", "interviewing", "closed"),
    ("application", "result"): ("no_response", "hr_call", "interview", "offer", "rejected"),
    ("ingest_run", "status"): ("running", "succeeded", "failed"),
    ("ingest_run", "trigger"): ("scheduled", "manual"),
}

# job_preference fields that can be switched to hard filters (spec 4.1).
HARD_FILTER_FIELDS = (
    "title_keywords",
    "exclude_keywords",
    "locations",
    "remote_preference",
    "min_salary",
    "exclude_companies",
)


def _enum_check(table: str, column: str) -> sa.CheckConstraint:
    values = ", ".join(f"'{v}'" for v in ENUMS[(table, column)])
    return sa.CheckConstraint(f"{column} IN ({values})", name=f"ck_{table}_{column}")


def _pk() -> sa.Column:
    return sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True)


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _updated_at() -> sa.Column:
    return sa.Column(
        "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _text_array(name: str) -> sa.Column:
    return sa.Column(name, ARRAY(sa.Text), nullable=False, server_default=sa.text("'{}'"))


def _posting_fk() -> sa.Column:
    return sa.Column(
        "posting_id",
        sa.BigInteger,
        sa.ForeignKey("job_posting.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def _score_check(table: str, column: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} BETWEEN 0 AND 100", name=f"ck_{table}_{column}_range")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "experience_item",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("org", sa.Text),
        sa.Column("period_start", sa.Date),
        sa.Column("period_end", sa.Date),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("metrics", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _text_array("tags"),
        sa.Column("status", sa.Text, nullable=False, server_default="done"),
        sa.Column("visibility", sa.Text, nullable=False, server_default="public"),
        sa.Column("search_text", sa.Text, nullable=False, server_default=""),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("content_hash", sa.Text, nullable=False),
        _created_at(),
        _updated_at(),
        _enum_check("experience_item", "kind"),
        _enum_check("experience_item", "status"),
        _enum_check("experience_item", "visibility"),
        sa.CheckConstraint("id <> ''", name="ck_experience_item_id_not_empty"),
        sa.CheckConstraint("text <> ''", name="ck_experience_item_text_not_empty"),
        sa.CheckConstraint(
            "jsonb_typeof(metrics) = 'object'", name="ck_experience_item_metrics_is_object"
        ),
        sa.CheckConstraint(
            "period_end IS NULL OR period_start IS NULL OR period_end >= period_start",
            name="ck_experience_item_period_order",
        ),
    )
    # pgvector's type is not known to SQLAlchemy core; add it with plain DDL.
    op.execute(f"ALTER TABLE experience_item ADD COLUMN embedding vector({EMBEDDING_DIM})")
    op.execute(
        "CREATE INDEX ix_experience_item_search_text ON experience_item "
        "USING gin (to_tsvector('simple', search_text))"
    )
    op.execute(
        "CREATE INDEX ix_experience_item_embedding ON experience_item "
        "USING hnsw (embedding vector_cosine_ops)"
    )
    op.create_index("ix_experience_item_tags", "experience_item", ["tags"], postgresql_using="gin")

    hard_fields = ", ".join(f"'{f}'" for f in HARD_FILTER_FIELDS)
    op.create_table(
        "job_preference",
        sa.Column("id", sa.SmallInteger, primary_key=True, server_default="1"),
        _text_array("title_keywords"),
        _text_array("exclude_keywords"),
        _text_array("locations"),
        sa.Column("remote_preference", sa.Text, nullable=False, server_default="any"),
        sa.Column("min_salary", sa.Integer),
        sa.Column("salary_currency", sa.Text),
        _text_array("exclude_companies"),
        _text_array("preferred_domains"),
        _text_array("hard_filters"),
        _updated_at(),
        sa.CheckConstraint("id = 1", name="ck_job_preference_single_row"),
        _enum_check("job_preference", "remote_preference"),
        sa.CheckConstraint(
            "min_salary IS NULL OR min_salary >= 0", name="ck_job_preference_min_salary_nonneg"
        ),
        sa.CheckConstraint(
            f"hard_filters <@ ARRAY[{hard_fields}]::text[]",
            name="ck_job_preference_hard_filters_valid",
        ),
    )

    op.create_table(
        "ingest_run",
        _pk(),
        sa.Column("trigger", sa.Text, nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.Text, nullable=False, server_default="running"),
        sa.Column("emails_processed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("source_stats", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("new_jobs", sa.Integer, nullable=False, server_default="0"),
        sa.Column("duplicate_jobs", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.Text),
        _enum_check("ingest_run", "status"),
        _enum_check("ingest_run", "trigger"),
        sa.CheckConstraint(
            "emails_processed >= 0 AND new_jobs >= 0 AND duplicate_jobs >= 0",
            name="ck_ingest_run_counts_nonneg",
        ),
        sa.CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="ck_ingest_run_finished_after_start",
        ),
        sa.CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)",
            name="ck_ingest_run_finished_iff_not_running",
        ),
    )
    op.create_index("ix_ingest_run_started_at", "ingest_run", ["started_at"])

    op.create_table(
        "alert_email",
        _pk(),
        sa.Column("gmail_message_id", sa.Text, nullable=False, unique=True),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parse_status", sa.Text, nullable=False),
        sa.Column("job_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("parser_version", sa.Text, nullable=False),
        sa.Column("raw_file_key", sa.Text),
        sa.Column(
            "ingest_run_id", sa.BigInteger, sa.ForeignKey("ingest_run.id", ondelete="SET NULL")
        ),
        _created_at(),
        _enum_check("alert_email", "parse_status"),
        sa.CheckConstraint("job_count >= 0", name="ck_alert_email_job_count_nonneg"),
        sa.CheckConstraint("source <> ''", name="ck_alert_email_source_not_empty"),
    )

    op.create_table(
        "job_posting",
        _pk(),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("source_job_id", sa.Text),
        sa.Column("url", sa.Text),
        sa.Column("company", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("location", sa.Text),
        sa.Column("salary_text", sa.Text),
        sa.Column("snippet", sa.Text),
        sa.Column("jd_text", sa.Text),
        sa.Column("jd_status", sa.Text, nullable=False, server_default="snippet_only"),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("seen_count", sa.Integer, nullable=False, server_default="1"),
        sa.Column("triage_status", sa.Text, nullable=False, server_default="new"),
        sa.Column(
            "alert_email_id", sa.BigInteger, sa.ForeignKey("alert_email.id", ondelete="SET NULL")
        ),
        _enum_check("job_posting", "jd_status"),
        _enum_check("job_posting", "triage_status"),
        sa.CheckConstraint("seen_count >= 1", name="ck_job_posting_seen_count_positive"),
        sa.CheckConstraint(
            "jd_status <> 'full' OR (jd_text IS NOT NULL AND jd_text <> '')",
            name="ck_job_posting_full_jd_has_text",
        ),
        sa.UniqueConstraint("source", "source_job_id", name="uq_job_posting_source_job"),
    )
    op.create_index("ix_job_posting_dedupe_key", "job_posting", ["dedupe_key"])
    op.create_index("ix_job_posting_first_seen_at", "job_posting", ["first_seen_at"])

    op.create_table(
        "job_screening",
        _pk(),
        _posting_fk(),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("hard_filter_passed", sa.Boolean, nullable=False),
        _text_array("hard_filter_reasons"),
        _text_array("matched_item_ids"),
        sa.Column("reason", sa.Text),
        sa.Column("screen_version", sa.Text, nullable=False),
        _created_at(),
        _score_check("job_screening", "score"),
    )

    op.create_table(
        "job_requirement",
        _pk(),
        _posting_fk(),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("source_span", sa.Text, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("years_min", sa.Numeric(4, 1)),
        _enum_check("job_requirement", "type"),
        _enum_check("job_requirement", "category"),
        sa.CheckConstraint(
            "years_min IS NULL OR years_min >= 0", name="ck_job_requirement_years_min_nonneg"
        ),
    )

    op.create_table(
        "fit_assessment",
        _pk(),
        _posting_fk(),
        sa.Column("overall_score", sa.Integer, nullable=False),
        sa.Column("recommendation", sa.Text, nullable=False),
        sa.Column("recruiter_summary", sa.Text, nullable=False),
        sa.Column("career_window", sa.Text, nullable=False),
        sa.Column("recent_years", sa.Numeric(4, 1), nullable=False),
        sa.Column("total_years", sa.Numeric(4, 1), nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("prompt_version", sa.Text, nullable=False),
        _created_at(),
        _score_check("fit_assessment", "overall_score"),
        _enum_check("fit_assessment", "recommendation"),
        _enum_check("fit_assessment", "career_window"),
        sa.CheckConstraint(
            "recent_years >= 0 AND total_years >= recent_years",
            name="ck_fit_assessment_years_consistent",
        ),
    )

    op.create_table(
        "requirement_match",
        _pk(),
        sa.Column(
            "assessment_id",
            sa.BigInteger,
            sa.ForeignKey("fit_assessment.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requirement_id",
            sa.BigInteger,
            sa.ForeignKey("job_requirement.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("verdict", sa.Text, nullable=False),
        _text_array("evidence_item_ids"),
        sa.Column("reason", sa.Text, nullable=False),
        _enum_check("requirement_match", "verdict"),
        # Defense in depth for spec 4.3: met / partial must cite evidence.
        sa.CheckConstraint(
            "verdict = 'gap' OR cardinality(evidence_item_ids) > 0",
            name="ck_requirement_match_evidence_required",
        ),
        sa.CheckConstraint("reason <> ''", name="ck_requirement_match_reason_not_empty"),
        sa.UniqueConstraint(
            "assessment_id", "requirement_id", name="uq_requirement_match_assessment_requirement"
        ),
    )

    op.create_table(
        "resume_version",
        _pk(),
        _posting_fk(),
        sa.Column("career_window", sa.Text, nullable=False),
        sa.Column("bullets", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("typst_source", sa.Text),
        sa.Column("pdf_path", sa.Text),
        sa.Column("validation", JSONB),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("graph_thread_id", sa.Text),
        _created_at(),
        _enum_check("resume_version", "career_window"),
        sa.CheckConstraint(
            "jsonb_typeof(bullets) = 'array'", name="ck_resume_version_bullets_is_array"
        ),
    )
    op.create_index("ix_resume_version_graph_thread_id", "resume_version", ["graph_thread_id"])

    op.create_table(
        "application",
        _pk(),
        _posting_fk(),
        sa.Column(
            "resume_version_id",
            sa.BigInteger,
            sa.ForeignKey("resume_version.id", ondelete="SET NULL"),
        ),
        sa.Column("status", sa.Text, nullable=False, server_default="preparing"),
        sa.Column("applied_on", sa.Date),
        sa.Column("recruiter_contact", sa.Text),
        sa.Column("next_follow_up", sa.Date),
        sa.Column("result", sa.Text),
        sa.Column("notes", sa.Text),
        _created_at(),
        _updated_at(),
        _enum_check("application", "status"),
        _enum_check("application", "result"),  # NULL (no result yet) passes a CHECK
    )
    op.create_index("ix_application_next_follow_up", "application", ["next_follow_up"])

    op.create_table(
        "rule",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("check_fn", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.CheckConstraint("check_fn <> ''", name="ck_rule_check_fn_not_empty"),
    )


def downgrade() -> None:
    # The vector extension is left installed: dropping it needs extra privileges and other
    # schemas may rely on it.
    for table in (
        "rule",
        "application",
        "resume_version",
        "requirement_match",
        "fit_assessment",
        "job_requirement",
        "job_screening",
        "job_posting",
        "alert_email",
        "ingest_run",
        "job_preference",
        "experience_item",
    ):
        op.drop_table(table)
