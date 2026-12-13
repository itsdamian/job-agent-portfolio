"""resume_version becomes a snapshot store: status, content, source record, files and hashes.

A draft row can change freely. Once a row is ``approved`` the database refuses to UPDATE or DELETE
it (a trigger, so it holds even for SQL that bypasses the application), and an approved row must
carry everything a snapshot consists of (a CHECK). Regenerating a resume adds a new row.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_GUARD = """
CREATE FUNCTION resume_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.status = 'approved' AND OLD.status = 'draft' THEN
        -- a draft becomes a snapshot only with everything a snapshot consists of
        IF NEW.content IS NULL OR NEW.source_record IS NULL OR NEW.approved_at IS NULL
           OR NEW.pdf_path IS NULL OR NEW.docx_key IS NULL
           OR NEW.pdf_sha256 IS NULL OR NEW.docx_sha256 IS NULL THEN
            RAISE EXCEPTION 'resume_version % cannot be approved without its record', OLD.id
                USING ERRCODE = 'restrict_violation';
        END IF;
    END IF;
    IF OLD.status = 'approved' THEN
        RAISE EXCEPTION
            'resume_version % is an approved snapshot and cannot be % (regenerate for a new one)',
            OLD.id, lower(TG_OP)
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$
"""


_TRUNCATE_GUARD = """
CREATE FUNCTION resume_version_truncate_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM resume_version WHERE status = 'approved') THEN
        RAISE EXCEPTION 'resume_version holds approved snapshots and cannot be truncated'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NULL;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "resume_version", sa.Column("status", sa.Text, nullable=False, server_default="draft")
    )
    op.add_column("resume_version", sa.Column("content", JSONB))
    op.add_column("resume_version", sa.Column("source_record", JSONB))
    op.add_column("resume_version", sa.Column("docx_key", sa.Text))
    op.add_column("resume_version", sa.Column("pdf_sha256", sa.Text))
    op.add_column("resume_version", sa.Column("docx_sha256", sa.Text))
    op.add_column(
        "resume_version",
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default="0"),
    )
    # Rows made before snapshots existed keep their meaning: approved ones stay approved.
    op.execute("UPDATE resume_version SET status = 'approved' WHERE approved_at IS NOT NULL")
    op.create_check_constraint(
        "ck_resume_version_status", "resume_version", "status IN ('draft', 'approved')"
    )
    op.create_check_constraint("ck_resume_version_cost_nonneg", "resume_version", "cost_usd >= 0")
    # Legacy approved rows predate the snapshot files, so only rows approved from now on need them:
    # they are recognised by having a source record.
    op.create_check_constraint(
        "ck_resume_version_approved_complete",
        "resume_version",
        "source_record IS NULL OR status <> 'approved' OR ("
        "content IS NOT NULL AND approved_at IS NOT NULL AND pdf_path IS NOT NULL "
        "AND docx_key IS NOT NULL AND pdf_sha256 IS NOT NULL AND docx_sha256 IS NOT NULL)",
    )
    op.create_index("ix_resume_version_posting_status", "resume_version", ["posting_id", "status"])
    op.execute(_GUARD)
    op.execute(
        "CREATE TRIGGER resume_version_immutable BEFORE UPDATE OR DELETE ON resume_version "
        "FOR EACH ROW EXECUTE FUNCTION resume_version_guard()"
    )
    op.execute(_TRUNCATE_GUARD)
    op.execute(
        "CREATE TRIGGER resume_version_no_truncate BEFORE TRUNCATE ON resume_version "
        "FOR EACH STATEMENT EXECUTE FUNCTION resume_version_truncate_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER resume_version_no_truncate ON resume_version")
    op.execute("DROP FUNCTION resume_version_truncate_guard()")
    op.execute("DROP TRIGGER resume_version_immutable ON resume_version")
    op.execute("DROP FUNCTION resume_version_guard()")
    op.drop_index("ix_resume_version_posting_status", table_name="resume_version")
    op.drop_constraint("ck_resume_version_approved_complete", "resume_version")
    op.drop_constraint("ck_resume_version_cost_nonneg", "resume_version")
    op.drop_constraint("ck_resume_version_status", "resume_version")
    for column in (
        "cost_usd",
        "docx_sha256",
        "pdf_sha256",
        "docx_key",
        "source_record",
        "content",
        "status",
    ):
        op.drop_column("resume_version", column)
