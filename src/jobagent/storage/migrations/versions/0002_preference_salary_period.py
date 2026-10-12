"""job_preference: salary period, and salary fields that are set together.

min_salary needs a currency and a period to mean anything (TWD 60000 per month vs per year),
so the three columns are all set or all null.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SALARY_PERIODS = ("hour", "month", "year")


def upgrade() -> None:
    op.add_column("job_preference", sa.Column("salary_period", sa.Text))
    # Bring rows written under 0001 (or left by a downgrade) in line before the checks:
    # an amount without a period is taken as monthly, a missing or malformed currency as
    # TWD, and currency/period without an amount are cleared.
    op.execute(
        "UPDATE job_preference SET salary_currency = upper(btrim(salary_currency)) "
        "WHERE salary_currency IS NOT NULL"
    )
    op.execute(
        "UPDATE job_preference SET salary_currency = NULL, salary_period = NULL "
        "WHERE min_salary IS NULL"
    )
    op.execute(
        "UPDATE job_preference SET "
        "  salary_period = coalesce(salary_period, 'month'), "
        "  salary_currency = CASE WHEN salary_currency ~ '^[A-Z]{3}$' "
        "                         THEN salary_currency ELSE 'TWD' END "
        "WHERE min_salary IS NOT NULL"
    )
    periods = ", ".join(f"'{p}'" for p in SALARY_PERIODS)
    op.create_check_constraint(
        "ck_job_preference_salary_period", "job_preference", f"salary_period IN ({periods})"
    )
    op.create_check_constraint(
        "ck_job_preference_salary_complete",
        "job_preference",
        "(min_salary IS NULL) = (salary_currency IS NULL) "
        "AND (min_salary IS NULL) = (salary_period IS NULL)",
    )
    op.create_check_constraint(
        "ck_job_preference_salary_currency_code",
        "job_preference",
        "salary_currency IS NULL OR salary_currency ~ '^[A-Z]{3}$'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_job_preference_salary_currency_code", "job_preference", type_="check")
    op.drop_constraint("ck_job_preference_salary_complete", "job_preference", type_="check")
    op.drop_constraint("ck_job_preference_salary_period", "job_preference", type_="check")
    op.drop_column("job_preference", "salary_period")
