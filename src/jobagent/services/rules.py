"""Style rules in the database and the functions that judge them (plan D8, Task 38).

The ``rule`` table says which rules exist and are enabled and names, in ``check_fn``, the function
that checks each. ``ensure_rules`` runs when a process starts (api, worker): it adds the built-in
rules that are missing and refuses to go on if an enabled rule names a function the code does not
have, so a typo or a removed function is a failed start, not a rule that silently never runs.
"""

from collections.abc import Collection

from sqlalchemy import Engine

from jobagent.core.validators import Context, Finding, ResumeDraft, SourceItems
from jobagent.core.validators.style_rules import (
    BUILTIN_RULES,
    STYLE_CHECKS,
    run_style_rules,
)
from jobagent.settings import Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import rules as repo


class UnknownRuleFunctionError(RuntimeError):
    """An enabled rule names a check function that does not exist. The message lists the rule ids
    and function names (code identifiers), never rule text."""

    def __init__(self, missing: dict[str, str]) -> None:
        listed = ", ".join(f"{rule_id} -> {fn!r}" for rule_id, fn in sorted(missing.items()))
        super().__init__(f"enabled rules without a check function: {listed}")
        self.missing = missing


def sync_builtin_rules(engine: Engine) -> int:
    """Insert the built-in rules the table lacks (enabled); existing rows are not touched."""
    with engine.begin() as conn:
        return repo.insert_missing(conn, [(r.id, r.description, r.check_fn) for r in BUILTIN_RULES])


def missing_functions(
    engine: Engine, available: Collection[str] = tuple(STYLE_CHECKS)
) -> dict[str, str]:
    """{rule id: check_fn} of the enabled rules whose function is not in ``available``."""
    with engine.connect() as conn:
        rows = repo.list_rules(conn, enabled_only=True)
    return {r.id: r.check_fn for r in rows if r.check_fn not in available}


def verify_rules(engine: Engine, available: Collection[str] = tuple(STYLE_CHECKS)) -> None:
    missing = missing_functions(engine, available)
    if missing:
        raise UnknownRuleFunctionError(missing)


def ensure_rules(engine: Engine) -> None:
    """The start-up step: built-in rules present, every enabled rule has its function."""
    sync_builtin_rules(engine)
    verify_rules(engine)


def ensure_rules_for(settings: Settings) -> None:
    """``ensure_rules`` with a short-lived connection pool (a process that has no engine yet)."""
    engine = make_engine(settings.database_url)
    try:
        ensure_rules(engine)
    finally:
        engine.dispose()


def run_enabled_style_rules(
    engine: Engine, draft: ResumeDraft, items: SourceItems, context: Context
) -> list[Finding]:
    """Check the draft against every enabled rule in the table."""
    verify_rules(engine)
    with engine.connect() as conn:
        names = [r.check_fn for r in repo.list_rules(conn, enabled_only=True)]
    return run_style_rules(draft, items, context, names)
