"""SQLAlchemy Core table definitions mirroring the Alembic migrations.

Only the columns the application reads or writes are declared; the migrations stay the
source of truth for constraints and indexes. Tables are added here as repositories need them.
"""

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    MetaData,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

EMBEDDING_DIM = 1024

metadata = MetaData()

experience_item = Table(
    "experience_item",
    metadata,
    Column("id", Text, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("org", Text),
    Column("period_start", Date),
    Column("period_end", Date),
    Column("text", Text, nullable=False),
    Column("metrics", JSONB, nullable=False),
    Column("tags", ARRAY(Text), nullable=False),
    Column("status", Text, nullable=False),
    Column("visibility", Text, nullable=False),
    Column("search_text", Text, nullable=False),
    Column("active", Boolean, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("embedding", Vector(EMBEDDING_DIM)),
    Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)),
)

resume_version = Table(
    "resume_version",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("bullets", JSONB, nullable=False),
)
