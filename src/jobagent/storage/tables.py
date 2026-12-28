"""SQLAlchemy Core table definitions mirroring the Alembic migrations.

Only the columns the application reads or writes are declared; the migrations stay the
source of truth for constraints and indexes. Tables are added here as repositories need them.
"""

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    Table,
    Text,
    false,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

metadata = MetaData()

experience_item = Table(
    "experience_item",
    metadata,
    Column("id", Text, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("org", Text),
    Column("period_start", Date),
    Column("period_end", Date),
    Column("text", Text, nullable=False),
    Column("metrics", JSONB, nullable=False),
    Column("tags", ARRAY(Text), nullable=False),
    Column("status", Text, nullable=False),
    Column("visibility", Text, nullable=False),
    Column("counts_toward_tenure", Boolean, nullable=False),
    Column("search_text", Text, nullable=False),
    Column("active", Boolean, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("embedding", Vector()),  # dimension: embedding_meta
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

embedding_meta = Table(
    "embedding_meta",
    metadata,
    Column("id", SmallInteger, primary_key=True),
    Column("model", Text, nullable=False),
    Column("revision", Text, nullable=False),
    Column("dim", Integer, nullable=False),
    Column("passage_prefix", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

ingest_run = Table(
    "ingest_run",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("trigger", Text, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    Column("status", Text, nullable=False),
    Column("emails_processed", Integer, nullable=False),
    Column("source_stats", JSONB, nullable=False),
    Column("new_jobs", Integer, nullable=False),
    Column("duplicate_jobs", Integer, nullable=False),
    Column("error", Text),
)

alert_email = Table(
    "alert_email",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("gmail_message_id", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("parse_status", Text, nullable=False),
    Column("job_count", Integer, nullable=False),
    Column("parser_version", Text, nullable=False),
    Column("raw_file_key", Text),
    Column("ingest_run_id", BigInteger),
)

job_posting = Table(
    "job_posting",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("source", Text, nullable=False),
    Column("source_job_id", Text),
    Column("url", Text),
    Column("company", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("location", Text),
    Column("salary_text", Text),
    Column("snippet", Text),
    Column("jd_text", Text),
    Column("jd_status", Text, nullable=False),
    Column("jd_parse_status", Text, nullable=False),
    Column("jd_parse_issues", JSONB, nullable=False),
    Column("dedupe_key", Text, nullable=False),
    Column("first_seen_at", DateTime(timezone=True), nullable=False),
    Column("seen_count", Integer, nullable=False),
    Column("triage_status", Text, nullable=False),
    Column("alert_email_id", BigInteger),
)

job_requirement = Table(
    "job_requirement",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("posting_id", BigInteger, nullable=False),
    Column("text", Text, nullable=False),
    Column("source_span", Text, nullable=False),
    Column("type", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("years_min", Numeric(4, 1)),
)

fit_assessment = Table(
    "fit_assessment",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("posting_id", BigInteger, nullable=False),
    Column("overall_score", Integer, nullable=False),
    Column("recommendation", Text, nullable=False),
    Column("recruiter_summary", Text, nullable=False),
    Column("career_window", Text, nullable=False),
    Column("recent_years", Numeric(4, 1), nullable=False),
    Column("total_years", Numeric(4, 1), nullable=False),
    Column("model", Text, nullable=False),
    Column("prompt_version", Text, nullable=False),
    Column("used_private", Boolean, nullable=False, server_default=true()),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

llm_call = Table(
    "llm_call",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("purpose", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost_usd", Numeric(12, 6), nullable=False),
    Column("status", Text, nullable=False),
    Column("posting_id", BigInteger),
    Column("prompt_label", Text),
)

budget_reservation = Table(
    "budget_reservation",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("posting_id", BigInteger),
    Column("amount_usd", Numeric(12, 6), nullable=False),
    Column("confirmed", Boolean, nullable=False, server_default=false()),
    Column("released_at", DateTime(timezone=True)),
)

requirement_match = Table(
    "requirement_match",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("assessment_id", BigInteger, nullable=False),
    Column("requirement_id", BigInteger, nullable=False),
    Column("verdict", Text, nullable=False),
    Column("evidence_item_ids", ARRAY(Text), nullable=False),
    Column("reason", Text, nullable=False),
)

resume_version = Table(
    "resume_version",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("posting_id", BigInteger, nullable=False),
    Column("career_window", Text, nullable=False),
    Column("bullets", JSONB, nullable=False),
    Column("typst_source", Text),
    Column("pdf_path", Text),
    Column("validation", JSONB),
    Column("approved_at", DateTime(timezone=True)),
    Column("graph_thread_id", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # snapshots (migration 0009): an approved row is immutable, enforced by a trigger
    Column("status", Text, nullable=False),
    Column("content", JSONB),
    Column("source_record", JSONB),
    Column("docx_key", Text),
    Column("pdf_sha256", Text),
    Column("docx_sha256", Text),
    Column("cost_usd", Numeric(12, 6), nullable=False),
)

application = Table(
    "application",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("posting_id", BigInteger, nullable=False),
    Column("resume_version_id", BigInteger),
    Column("status", Text, nullable=False),
    Column("applied_on", Date),
    Column("notes", Text),
    Column("score_at_apply", JSONB),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

job_preference = Table(
    "job_preference",
    metadata,
    Column("id", SmallInteger, primary_key=True),
    Column("title_keywords", ARRAY(Text), nullable=False),
    Column("exclude_keywords", ARRAY(Text), nullable=False),
    Column("locations", ARRAY(Text), nullable=False),
    Column("remote_preference", Text, nullable=False),
    Column("min_salary", Integer),
    Column("salary_currency", Text),
    Column("salary_period", Text),
    Column("exclude_companies", ARRAY(Text), nullable=False),
    Column("preferred_domains", ARRAY(Text), nullable=False),
    Column("hard_filters", ARRAY(Text), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


job_screening = Table(
    "job_screening",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("posting_id", BigInteger, nullable=False),
    Column("score", Integer, nullable=False),
    Column("hard_filter_passed", Boolean, nullable=False),
    Column("hard_filter_reasons", ARRAY(Text), nullable=False),
    Column("matched_item_ids", ARRAY(Text), nullable=False),
    Column("reason", Text),
    Column("screen_version", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

rule = Table(
    "rule",
    metadata,
    Column("id", Text, primary_key=True),
    Column("description", Text, nullable=False),
    Column("check_fn", Text, nullable=False),
    Column("enabled", Boolean, nullable=False),
)


prepare_run = Table(
    "prepare_run",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("run_id", BigInteger, nullable=False),
    Column("posting_id", BigInteger, nullable=False),
    Column("step", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("error", Text),
    Column("estimate_usd", Numeric(12, 6), nullable=False),
    Column("reservation_id", BigInteger),
    Column("resume_version_id", BigInteger),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
)
