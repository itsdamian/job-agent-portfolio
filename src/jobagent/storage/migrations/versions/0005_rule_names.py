"""rule: ids and function names are identifiers.

``check_fn`` names a function in the code and ``id`` is what the code logs and a user writes
rows against; both are lower-case identifiers (letters, digits, underscore). Built-in rules keep
their function name as id; an older kebab-case id is renamed (``no-em-dash`` -> ``no_em_dash``).

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-17
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PATTERN = "^[a-z_][a-z0-9_]{0,63}$"


class RuleNamesError(RuntimeError):
    """Rows that would break the new constraints; the message lists them in one line."""


def upgrade() -> None:
    # A kebab-case id becomes snake_case. If the snake_case row exists already (the new program
    # synced before this migration ran, or someone added it), it takes over the old row's switch
    # and description first, so a rule the user turned off stays off; then the old row goes.
    op.execute(
        "UPDATE rule n SET enabled = o.enabled, description = o.description "
        "FROM rule o WHERE o.id LIKE '%-%' AND n.id = replace(o.id, '-', '_')"
    )
    op.execute(
        "DELETE FROM rule r WHERE r.id LIKE '%-%' AND EXISTS "
        "(SELECT 1 FROM rule o WHERE o.id = replace(r.id, '-', '_'))"
    )
    op.execute("UPDATE rule SET id = replace(id, '-', '_') WHERE id LIKE '%-%'")
    # Rows the constraint would refuse are named here, instead of a bare constraint violation.
    bad = op.get_bind().execute(
        sa.text(
            "SELECT id, check_fn FROM rule WHERE id !~ :pattern OR check_fn !~ :pattern "
            "ORDER BY id LIMIT 20"
        ),
        {"pattern": PATTERN},
    )
    problems = []
    for rule_id, check_fn in bad:
        wrong = []
        if not re.fullmatch(PATTERN, rule_id):
            wrong.append(f"id {rule_id[:60]!r}")
        if not re.fullmatch(PATTERN, check_fn):
            wrong.append(f"check_fn {check_fn[:60]!r} (rule {rule_id[:60]!r})")
        problems.append(" and ".join(wrong))
    if problems:
        raise RuleNamesError(
            "rule rows whose id or check_fn is not a lower-case identifier "
            "(^[a-z_][a-z0-9_]{0,63}$): " + "; ".join(problems) + "; rename or delete them, "
            "then run the migration again"
        )
    op.create_check_constraint("ck_rule_id_identifier", "rule", f"id ~ '{PATTERN}'")
    op.create_check_constraint("ck_rule_check_fn_identifier", "rule", f"check_fn ~ '{PATTERN}'")


def downgrade() -> None:
    op.drop_constraint("ck_rule_check_fn_identifier", "rule", type_="check")
    op.drop_constraint("ck_rule_id_identifier", "rule", type_="check")
