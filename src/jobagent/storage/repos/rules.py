"""The ``rule`` table: the user's style rules, each naming a check function (plan D8). Functions
take a Connection; callers own the transaction."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, select
from sqlalchemy.dialects.postgresql import insert

from jobagent.storage.tables import rule


@dataclass(frozen=True, slots=True)
class RuleRow:
    id: str
    description: str
    check_fn: str
    enabled: bool


def list_rules(conn: Connection, *, enabled_only: bool = False) -> list[RuleRow]:
    statement = select(rule.c.id, rule.c.description, rule.c.check_fn, rule.c.enabled)
    if enabled_only:
        statement = statement.where(rule.c.enabled.is_(True))
    return [RuleRow(*row) for row in conn.execute(statement.order_by(rule.c.id))]


def insert_missing(conn: Connection, rows: Sequence[tuple[str, str, str]]) -> int:
    """Add the (id, description, check_fn) rows that are not in the table yet, enabled. Rows that
    exist are left alone: the user may have switched one off or reworded it."""
    added = 0
    for rule_id, description, check_fn in rows:
        result = conn.execute(
            insert(rule)
            .values(id=rule_id, description=description, check_fn=check_fn, enabled=True)
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(rule.c.id)
        )
        added += len(result.all())
    return added
