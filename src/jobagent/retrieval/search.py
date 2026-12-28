"""Hybrid experience search (plan D3): full-text + vector, fused with RRF.

Lexical route: the query is tokenized exactly like ``search_text`` (jieba search mode +
lexicon, so compounds also yield their parts: "訊息佇列" -> 訊息, 佇列, 訊息佇列) and each
token becomes its own ``plainto_tsquery``; the tokens are OR-ed, because ``plainto_tsquery``
over the whole string ANDs every word and a long query would then match almost nothing.
Queries will mostly be JD requirement sentences whose wording differs from the experience
items, so recall matters more than precision here. English stop words are removed on both
sides (tokenize.py). Items are ordered by how many different query tokens they match, then
by ``ts_rank_cd``; RRF with the vector route handles precision.

Vector route: cosine distance on the HNSW index. Both routes apply the same filters (active
items only, public unless ``include_private``, optional tag overlap) and return 30 ids; RRF
fuses them by rank.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from jobagent.core.rrf import rrf
from jobagent.retrieval.compat import EmbeddingMismatchError, check_compatible
from jobagent.retrieval.embedder import Embedder
from jobagent.retrieval.tokenize import index_tokens

PER_ROUTE = 30
MAX_K = 100


@dataclass(frozen=True)
class SearchHit:
    id: str
    kind: str
    org: str | None
    text: str
    tags: tuple[str, ...]
    status: str
    visibility: str
    score: float
    lexical_rank: int | None
    vector_rank: int | None
    # Cosine similarity of the query to the item (None without an embedding). RRF keeps only ranks,
    # so every query gets "a best five"; this tells a close match from a far one.
    similarity: float | None = None


def _filters(tags: Sequence[str] | None, include_private: bool) -> tuple[str, dict[str, Any]]:
    clauses = ["active"]
    params: dict[str, Any] = {}
    if not include_private:
        clauses.append("visibility = 'public'")
    if tags:
        clauses.append("EXISTS (SELECT 1 FROM unnest(tags) AS t WHERE lower(t) = ANY(:tags))")
        params["tags"] = sorted({t.strip().lower() for t in tags if t.strip()})
    return " AND ".join(clauses), params


def lexical_ids(
    conn: Connection, query: str, *, tags: Sequence[str] | None, include_private: bool
) -> list[str]:
    tokens = list(dict.fromkeys(index_tokens(query)))  # unique, in order
    if not tokens:
        return []
    where, params = _filters(tags, include_private)
    tsquery = " || ".join(f"plainto_tsquery('simple', :tok{i})" for i in range(len(tokens)))
    # How many different query tokens an item matches ranks first: an item matching
    # "kafka" and "postgresql" beats one matching a single frequent word many times.
    distinct_hits = " + ".join(
        f"(to_tsvector('simple', search_text) @@ plainto_tsquery('simple', :tok{i}))::int"
        for i in range(len(tokens))
    )
    params.update({f"tok{i}": token for i, token in enumerate(tokens)})
    rows = conn.execute(
        text(
            f"WITH q AS (SELECT {tsquery} AS query) "
            "SELECT id FROM experience_item, q "
            f"WHERE {where} AND to_tsvector('simple', search_text) @@ q.query "
            f"ORDER BY ({distinct_hits}) DESC, "
            "ts_rank_cd(to_tsvector('simple', search_text), q.query) DESC, id "
            f"LIMIT {PER_ROUTE}"
        ),
        params,
    )
    return [row[0] for row in rows]


def vector_ids(
    conn: Connection,
    query_vector: Sequence[float],
    *,
    tags: Sequence[str] | None,
    include_private: bool,
) -> list[str]:
    where, params = _filters(tags, include_private)
    dim = int(len(query_vector))
    params["qvec"] = "[" + ",".join(repr(float(v)) for v in query_vector) + "]"
    # pgvector >= 0.8: keep scanning the HNSW graph until LIMIT rows pass the filters,
    # returning them in exact distance order.
    conn.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    rows = conn.execute(
        text(
            "SELECT id FROM experience_item "
            f"WHERE {where} AND embedding IS NOT NULL "
            # the column has no fixed dimension; the HNSW index is on this exact cast
            f"ORDER BY embedding::vector({dim}) <=> CAST(:qvec AS vector({dim})), id "
            f"LIMIT {PER_ROUTE}"
        ),
        params,
    )
    return [row[0] for row in rows]


def search_experience(
    conn: Connection,
    embedder: Embedder,
    query: str,
    *,
    tags: Sequence[str] | None = None,
    k: int = 10,
    include_private: bool = False,
) -> list[SearchHit]:
    """Top ``k`` active items for ``query``, best first, with each route's rank.

    Run inside a transaction (``SET LOCAL`` applies to it).
    """
    if not query.strip():
        raise ValueError("query must not be empty")
    if not 1 <= k <= MAX_K:
        raise ValueError(f"k must be between 1 and {MAX_K}")
    current = embedder.info()
    # embed before the check: its table lock must not be held during a slow HTTP call
    query_vector = embedder.embed_query(query)
    if len(query_vector) != current.dim or embedder.info() != current:
        raise EmbeddingMismatchError("the embedder changed during the search; try again")
    check_compatible(conn, current)
    rankings = {
        "lexical": lexical_ids(conn, query, tags=tags, include_private=include_private),
        "vector": vector_ids(conn, query_vector, tags=tags, include_private=include_private),
    }
    fused = rrf(rankings, k=k)
    if not fused:
        return []
    rows = conn.execute(
        text(
            "SELECT id, kind, org, text, tags, status, visibility, "
            "1 - (embedding <=> CAST(:qvec AS vector)) AS similarity FROM experience_item "
            "WHERE id = ANY(:ids)"
        ),
        {
            "ids": [f.id for f in fused],
            "qvec": "[" + ",".join(repr(float(v)) for v in query_vector) + "]",
        },
    )
    by_id = {row.id: row for row in rows}
    return [
        SearchHit(
            id=f.id,
            kind=by_id[f.id].kind,
            org=by_id[f.id].org,
            text=by_id[f.id].text,
            tags=tuple(by_id[f.id].tags),
            status=by_id[f.id].status,
            visibility=by_id[f.id].visibility,
            score=f.score,
            lexical_rank=f.ranks.get("lexical"),
            vector_rank=f.ranks.get("vector"),
            similarity=None if by_id[f.id].similarity is None else float(by_id[f.id].similarity),
        )
        for f in fused
    ]
