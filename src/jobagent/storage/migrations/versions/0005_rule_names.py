"""rule: ids and function names are identifiers.

``check_fn`` names a function in the code and ``id`` is what the code logs and a user writes
rows against; both are lower-case identifiers (letters, digits, underscore). Built-in rules keep
their function name as id; an older kebab-case id is renamed (``no-em-dash`` -> ``no_em_dash``).

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PATTERN = "^[a-z_][a-z0-9_]{0,63}$"


def upgrade() -> None:
    # a kebab-case id becomes snake_case unless that id exists already (then the old row goes)
    op.execute(
        "DELETE FROM rule r WHERE r.id LIKE '%-%' AND EXISTS "
        "(SELECT 1 FROM rule o WHERE o.id = replace(r.id, '-', '_'))"
    )
    op.execute("UPDATE rule SET id = replace(id, '-', '_') WHERE id LIKE '%-%'")
    op.create_check_constraint("ck_rule_id_identifier", "rule", f"id ~ '{PATTERN}'")
    op.create_check_constraint("ck_rule_check_fn_identifier", "rule", f"check_fn ~ '{PATTERN}'")


def downgrade() -> None:
    op.drop_constraint("ck_rule_check_fn_identifier", "rule", type_="check")
    op.drop_constraint("ck_rule_id_identifier", "rule", type_="check")
