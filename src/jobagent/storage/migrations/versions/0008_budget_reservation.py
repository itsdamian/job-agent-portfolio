"""budget_reservation: money set aside for a "prepare application" run while it works.

The daily budget check and the reservation happen in one transaction under an advisory lock,
so two requests cannot both pass when only one fits. A reservation is released when the run
ends; the rows stay so the number of runs started today can be counted.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "budget_reservation",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "posting_id", sa.BigInteger, sa.ForeignKey("job_posting.id", ondelete="SET NULL")
        ),
        sa.Column("amount_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("confirmed", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("amount_usd >= 0", name="ck_budget_reservation_amount_nonneg"),
    )
    op.create_index("ix_budget_reservation_at", "budget_reservation", ["at"])


def downgrade() -> None:
    op.drop_index("ix_budget_reservation_at", table_name="budget_reservation")
    op.drop_table("budget_reservation")
