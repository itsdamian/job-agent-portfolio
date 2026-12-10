"""storage/tables.py must describe what the migrations really built.

tables.py declares only the columns the application touches, so the check is one way: every
declared column exists with the same nullability and type family. Columns the migrations added
but tables.py does not know about are listed in ``UNDECLARED`` so that a new one is a decision,
not an accident.
"""

import psycopg
import pytest
from sqlalchemy import BigInteger as BigInt
from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, SmallInteger, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from jobagent.storage.tables import metadata

pytestmark = pytest.mark.integration

# information_schema.data_type for each SQLAlchemy type the tables use.
FAMILY = {
    BigInt: "bigint",
    SmallInteger: "smallint",  # before Integer: it is a subclass
    Integer: "integer",
    Text: "text",
    Boolean: "boolean",
    Date: "date",
    DateTime: "timestamp with time zone",
    Numeric: "numeric",
    JSONB: "jsonb",
    ARRAY: "ARRAY",
}

# Real columns that tables.py deliberately does not declare (the application never touches them).
UNDECLARED: dict[str, set[str]] = {
    "alert_email": {"created_at"},
    # P4-4 declares the whole table when it extends it for snapshots; delete this entry then.
    "resume_version": {
        "approved_at",
        "career_window",
        "created_at",
        "graph_thread_id",
        "pdf_path",
        "posting_id",
        "typst_source",
        "validation",
    },
}


def db_columns(url: str) -> dict[str, dict[str, tuple[str, bool, int | None, int | None]]]:
    """(type, nullable, numeric precision, numeric scale) per column."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT table_name, column_name, data_type, is_nullable, numeric_precision, "
            "numeric_scale FROM information_schema.columns WHERE table_schema = 'public'"
        ).fetchall()
    out: dict[str, dict[str, tuple[str, bool, int | None, int | None]]] = {}
    for table, column, data_type, nullable, precision, scale in rows:
        out.setdefault(table, {})[column] = (data_type, nullable == "YES", precision, scale)
    return out


def family(column) -> str:
    for sa_type, name in FAMILY.items():
        if isinstance(column.type, sa_type):
            return name
    if type(column.type).__name__.lower() == "vector":
        return "USER-DEFINED"
    raise AssertionError(f"add {type(column.type).__name__} to FAMILY")


def test_every_declared_column_exists_with_the_same_type_and_nullability(migrated_db_url):
    actual = db_columns(migrated_db_url)
    problems = []
    for table in metadata.tables.values():
        if table.name not in actual:
            problems.append(f"{table.name}: no such table")
            continue
        for column in table.columns:
            if column.name not in actual[table.name]:
                problems.append(f"{table.name}.{column.name}: not in the database")
                continue
            data_type, nullable, precision, scale = actual[table.name][column.name]
            # primary keys are NOT NULL in the database whatever tables.py says
            declared_nullable = column.nullable and not column.primary_key
            if data_type != family(column):
                problems.append(f"{table.name}.{column.name}: {data_type} vs {family(column)}")
            if isinstance(column.type, Numeric) and (column.type.precision, column.type.scale) != (
                precision,
                scale,
            ):
                problems.append(
                    f"{table.name}.{column.name}: numeric({precision},{scale}) vs "
                    f"({column.type.precision},{column.type.scale})"
                )
            if nullable != declared_nullable:
                problems.append(
                    f"{table.name}.{column.name}: nullable {nullable} vs {declared_nullable}"
                )
    assert not problems, "\n".join(problems)


def test_columns_tables_py_does_not_declare_are_a_known_list(migrated_db_url):
    actual = db_columns(migrated_db_url)
    surprises = {}
    for table in metadata.tables.values():
        extra = set(actual[table.name]) - {c.name for c in table.columns}
        extra -= UNDECLARED.get(table.name, set())
        if extra:
            surprises[table.name] = sorted(extra)
    assert not surprises, f"declare these in tables.py or list them in UNDECLARED: {surprises}"
