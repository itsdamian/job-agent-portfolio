"""experience_item: counts_toward_tenure.

A role can be left out of the years of experience (and of the career window) while staying
searchable and citable as evidence. Existing rows count, as before.

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "experience_item",
        sa.Column("counts_toward_tenure", sa.Boolean, nullable=False, server_default=sa.true()),
    )
    op.create_check_constraint(
        "ck_experience_item_tenure_flag_on_roles",
        "experience_item",
        "counts_toward_tenure OR kind = 'role'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_experience_item_tenure_flag_on_roles", "experience_item", type_="check")
    op.drop_column("experience_item", "counts_toward_tenure")
