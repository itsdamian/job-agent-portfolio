"""llm_call: one row per language-model call, for cost display and the daily budget.

Langfuse is optional, so cost cannot depend on it. ``posting_id`` is kept when known and set
to NULL if the posting is deleted, so spend history survives.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("ok", "failed")


def upgrade() -> None:
    op.create_table(
        "llm_call",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("purpose", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("input_tokens", sa.Integer, nullable=False),
        sa.Column("output_tokens", sa.Integer, nullable=False),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column(
            "posting_id",
            sa.BigInteger,
            sa.ForeignKey("job_posting.id", ondelete="SET NULL"),
        ),
        sa.Column("prompt_label", sa.Text),
        sa.CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in STATUSES) + ")",
            name="ck_llm_call_status",
        ),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0", name="ck_llm_call_tokens_nonneg"
        ),
        sa.CheckConstraint("cost_usd >= 0", name="ck_llm_call_cost_nonneg"),
    )
    op.create_index("ix_llm_call_at", "llm_call", ["at"])
    op.create_index("ix_llm_call_posting_id", "llm_call", ["posting_id"])


def downgrade() -> None:
    op.drop_index("ix_llm_call_posting_id", table_name="llm_call")
    op.drop_index("ix_llm_call_at", table_name="llm_call")
    op.drop_table("llm_call")
