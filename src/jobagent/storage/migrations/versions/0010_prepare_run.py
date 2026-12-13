"""prepare_run: the steps of one "prepare application" run, so a failed run can be retried.

One row per step of a run (``run_id`` groups them). A run is: parse the job description, assess the
fit, draft the resume. A retry starts a new run in which steps that are already done are recorded
as ``skipped``, so only the failed step costs anything again.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("pending", "running", "ok", "skipped", "failed", "needs_input")
STEPS = ("parse", "assess", "resume")


def upgrade() -> None:
    op.execute("CREATE SEQUENCE prepare_run_run_id_seq")
    op.create_table(
        "prepare_run",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("run_id", sa.BigInteger, nullable=False),
        sa.Column(
            "posting_id",
            sa.BigInteger,
            sa.ForeignKey("job_posting.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("step", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("error", sa.Text),
        sa.Column("estimate_usd", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("reservation_id", sa.BigInteger),
        sa.Column("resume_version_id", sa.BigInteger),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('" + "', '".join(STATUSES) + "')", name="ck_prepare_run_status"
        ),
        sa.CheckConstraint("step IN ('" + "', '".join(STEPS) + "')", name="ck_prepare_run_step"),
        sa.UniqueConstraint("run_id", "step", name="uq_prepare_run_step"),
    )
    op.create_index("ix_prepare_run_posting_run", "prepare_run", ["posting_id", "run_id"])


def downgrade() -> None:
    op.drop_index("ix_prepare_run_posting_run", table_name="prepare_run")
    op.drop_table("prepare_run")
    op.execute("DROP SEQUENCE prepare_run_run_id_seq")
