"""The single job_preference row (id = 1). Functions take a Connection; callers own the
transaction."""

from typing import Any

from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.postgresql import insert

from jobagent.core.preference import JobPreference, MinSalary
from jobagent.storage.tables import job_preference

_ROW_ID = 1
_LIST_FIELDS = (
    "title_keywords",
    "exclude_keywords",
    "locations",
    "exclude_companies",
    "preferred_domains",
    "hard_filters",
)


def get(conn: Connection, *, for_update: bool = False) -> JobPreference | None:
    statement = select(job_preference).where(job_preference.c.id == _ROW_ID)
    if for_update:
        statement = statement.with_for_update()
    row = conn.execute(statement).mappings().first()
    if row is None:
        return None
    salary = None
    if row["min_salary"] is not None:
        salary = MinSalary(
            amount=row["min_salary"],
            currency=row["salary_currency"],
            period=row["salary_period"],
        )
    return JobPreference(
        **{name: list(row[name]) for name in _LIST_FIELDS},
        remote_preference=row["remote_preference"],
        min_salary=salary,
    )


def _values(preference: JobPreference) -> dict[str, Any]:
    salary = preference.min_salary
    return {
        "id": _ROW_ID,
        **{name: list(getattr(preference, name)) for name in _LIST_FIELDS},
        "remote_preference": preference.remote_preference,
        "min_salary": salary.amount if salary else None,
        "salary_currency": salary.currency if salary else None,
        "salary_period": salary.period if salary else None,
    }


def insert_if_absent(conn: Connection, preference: JobPreference) -> bool:
    """Insert the row unless one exists; True when this call inserted it.

    Two concurrent first-time inits both see an empty table; with DO NOTHING the second
    waits for the first to commit and then inserts nothing instead of overwriting it.
    """
    statement = (
        insert(job_preference)
        .values(**_values(preference))
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(job_preference.c.id)
    )
    return conn.execute(statement).first() is not None


def save(conn: Connection, preference: JobPreference) -> None:
    """Insert or replace the row (explicit overwrite only)."""
    values = _values(preference)
    statement = insert(job_preference).values(**values)
    updates = {k: statement.excluded[k] for k in values if k != "id"}
    updates["updated_at"] = func.now()
    conn.execute(statement.on_conflict_do_update(index_elements=["id"], set_=updates))
