"""fit_assessment: used_private.

An assessment made with private experience items in view can carry their influence in its
score, years and wording. Demo mode hides such assessments instead of trying to filter them.
Rows that exist already may have been made either way, so they count as "used private".

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "fit_assessment",
        sa.Column("used_private", sa.Boolean, nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("fit_assessment", "used_private")
