"""Embedding model bookkeeping: the dimension is no longer fixed (spec R4).

``embedding_meta`` records which model made the stored vectors. The column becomes a plain
``vector``; the HNSW index moves to a cast expression of the recorded dimension. Existing
vectors are BGE-M3 (the only model before this revision), so the row is filled with it.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_experience_item_embedding"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE embedding_meta ("
        " id smallint PRIMARY KEY DEFAULT 1 CONSTRAINT ck_embedding_meta_single CHECK (id = 1),"
        " model text NOT NULL, revision text NOT NULL,"
        " dim integer NOT NULL CONSTRAINT ck_embedding_meta_dim CHECK (dim BETWEEN 1 AND 2000),"
        " passage_prefix text NOT NULL DEFAULT '',"
        " updated_at timestamptz NOT NULL DEFAULT now())"
    )
    op.execute(
        "INSERT INTO embedding_meta (model, revision, dim) VALUES "
        "('BAAI/bge-m3', '5617a9f61b028005a4858fdac845db406aefb181', 1024)"
    )
    op.execute(f"DROP INDEX {_INDEX}")
    op.execute("ALTER TABLE experience_item ALTER COLUMN embedding TYPE vector")
    op.execute(
        f"CREATE INDEX {_INDEX} ON experience_item "
        "USING hnsw ((embedding::vector(1024)) vector_cosine_ops)"
    )


def downgrade() -> None:
    # Fails, changing nothing, if the vectors are not 1024-dimensional: rebuild with BGE-M3 first.
    op.execute(f"DROP INDEX {_INDEX}")
    op.execute("ALTER TABLE experience_item ALTER COLUMN embedding TYPE vector(1024)")
    op.execute(f"CREATE INDEX {_INDEX} ON experience_item USING hnsw (embedding vector_cosine_ops)")
    op.execute("DROP TABLE embedding_meta")
