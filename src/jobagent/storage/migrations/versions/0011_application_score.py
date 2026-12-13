"""application.score_at_apply: what the AI scored the posting at the moment it was marked applied.

Scores change when a posting is assessed again, so the history keeps its own copy: the screening
score and the fit assessment (score, recommendation, model, when) as they were that day.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("application", sa.Column("score_at_apply", JSONB))


def downgrade() -> None:
    op.drop_column("application", "score_at_apply")
