"""job_posting: how the pasted job description was parsed.

``jd_parse_status`` says where the requirement parsing stands: pending (no JD yet, or not parsed),
parsed (every requirement passed the checks) or needs_review (some were refused or none were
found, a person has to look). ``jd_parse_issues`` lists why, as JSON: the reasons and a short
excerpt of each refused quote, never the model's raw output.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("pending", "parsed", "needs_review")


def upgrade() -> None:
    op.add_column(
        "job_posting",
        sa.Column("jd_parse_status", sa.Text, nullable=False, server_default="pending"),
    )
    op.add_column(
        "job_posting",
        sa.Column("jd_parse_issues", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    values = ", ".join(f"'{v}'" for v in STATUSES)
    op.create_check_constraint(
        "ck_job_posting_jd_parse_status", "job_posting", f"jd_parse_status IN ({values})"
    )
    op.create_check_constraint(
        "ck_job_posting_jd_parse_issues_array",
        "job_posting",
        "jsonb_typeof(jd_parse_issues) = 'array'",
    )
    # Requirements are parsed from a full job description, never from the alert snippet.
    op.create_check_constraint(
        "ck_job_posting_parsed_has_full_jd",
        "job_posting",
        "jd_parse_status = 'pending' OR jd_status = 'full'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_job_posting_parsed_has_full_jd", "job_posting", type_="check")
    op.drop_constraint("ck_job_posting_jd_parse_issues_array", "job_posting", type_="check")
    op.drop_constraint("ck_job_posting_jd_parse_status", "job_posting", type_="check")
    op.drop_column("job_posting", "jd_parse_issues")
    op.drop_column("job_posting", "jd_parse_status")
