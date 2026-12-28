"""Retrieval evaluation (spec R5): each search route on its own and the two fused.

The routes are the product's own (``lexical_ids`` / ``vector_ids``) and fusion is
``core.rrf``, so the numbers describe the search the application runs.
"""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from jobagent.core import metrics
from jobagent.core.rrf import rrf
from jobagent.core.screening import similarity_bounds
from jobagent.services.evaluation import Index

ROUTES = ("lexical", "vector", "fused")
TYPES = (
    "proper_noun", "zh_semantic", "cross_lingual", "zh_compound",
    "jd_sentence", "multi", "no_answer", "filter_leak",
)  # fmt: skip
MAIN_METRICS = ("recall@10", "mrr", "ndcg@10")
MAX_REGRESSION = 0.03  # spec R5.4
_DEPTH = 10


class DatasetError(Exception):
    """The evaluation set is malformed or names items the experience does not have."""


@dataclass(frozen=True)
class Query:
    id: str
    type: str
    split: str
    query: str
    relevant: dict[str, int]
    tags: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()


def load_dataset(path: Path) -> list[Query]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise DatasetError(f"cannot read {path}: {type(exc).__name__}") from None
    if not isinstance(raw, list) or not raw:
        raise DatasetError(f"{path}: expected a list of queries")
    queries = []
    for entry in raw:
        try:
            query = Query(
                id=entry["id"],
                type=entry["type"],
                split=entry["split"],
                query=entry["query"],
                relevant=dict(entry["relevant"]),
                tags=tuple(entry.get("tags", ())),
                forbidden=tuple(entry.get("forbidden", ())),
            )
        except (KeyError, TypeError, ValueError):
            raise DatasetError(f"{path}: a query is missing a field: {entry!r:.80}") from None
        if query.type not in TYPES or query.split not in ("dev", "holdout"):
            raise DatasetError(f"{path}: {query.id}: unknown type or split")
        if not query.query.strip() or any(g not in (1, 2) for g in query.relevant.values()):
            raise DatasetError(f"{path}: {query.id}: empty query or a grade other than 1 or 2")
        queries.append(query)
    if len({q.id for q in queries}) != len(queries):
        raise DatasetError(f"{path}: duplicate query id")
    return queries


def check_ids(queries: Sequence[Query], known: set[str]) -> None:
    """Spec R5.5: a label pointing at a renamed item stops the run before it scores anything."""
    missing = sorted({i for q in queries for i in (*q.relevant, *q.forbidden) if i not in known})
    if missing:
        raise DatasetError(f"labels name items that do not exist: {', '.join(missing)}")


def run(index: Index, queries: Sequence[Query]) -> dict[str, Any]:
    """The report: ids and numbers only (spec R5.4)."""
    check_ids(queries, index.item_ids())
    rows = [_one(index, query) for query in queries]
    info = index.info()
    by_type = {
        kind: _scores([r for r in rows if r["type"] == kind])
        for kind in TYPES
        if any(r["type"] == kind for r in rows)
    }
    return {
        "embedder": {"model": info.model, "revision": info.revision, "dim": info.dim},
        "items": len(index.item_ids()),
        "queries": len(rows),
        "overall": _scores(rows),
        "holdout": _scores([r for r in rows if r["split"] == "holdout"]),
        "by_type": by_type,
        "latency_ms": {
            route: {
                f"p{p}": round(metrics.percentile([r["ms"][route] for r in rows], p), 1)
                for p in (50, 95)
            }
            for route in ROUTES
        },
        "similarity": _similarity(rows),
        "paired": _paired(rows),
        "leaks": [{"query": r["id"], "ids": r["leaked"]} for r in rows if r["leaked"]],
        "per_query": rows,
    }


def _one(index: Index, query: Query) -> dict[str, Any]:
    tags = query.tags or None
    started = time.perf_counter()
    lexical = index.lexical(query.query, tags, False)
    lexical_done = time.perf_counter()
    vector_q = index.embed_query(query.query)
    vector = index.vector(vector_q, tags, False)
    vector_done = time.perf_counter()
    fused = (
        [f.id for f in rrf({"lexical": lexical, "vector": vector}, k=_DEPTH)]
        if (lexical or vector)
        else []
    )
    fused_done = time.perf_counter()
    ranked = {"lexical": lexical[:_DEPTH], "vector": vector[:_DEPTH], "fused": fused}
    top = index.similarity(vector_q, vector[0]) if vector else None
    best_relevant = max(
        (index.similarity(vector_q, i) for i in query.relevant if i in vector), default=None
    )
    row: dict[str, Any] = {
        "id": query.id,
        "type": query.type,
        "split": query.split,
        "ms": {
            "lexical": (lexical_done - started) * 1000,
            "vector": (vector_done - lexical_done) * 1000,
            "fused": (fused_done - started) * 1000,
        },
        "top_similarity": None if top is None else round(top, 4),
        "relevant_similarity": None if best_relevant is None else round(best_relevant, 4),
        # every route's whole result, not only the top: a leak anywhere counts
        "leaked": sorted(set(query.forbidden) & set(lexical + vector + fused)),
        "scores": {},
    }
    for route, ids in ranked.items():
        row["scores"][route] = {
            "recall@5": metrics.recall_at_k(ids, query.relevant, 5),
            "recall@10": metrics.recall_at_k(ids, query.relevant, 10),
            "mrr": metrics.reciprocal_rank(ids, query.relevant),
            "ndcg@10": metrics.ndcg_at_k(ids, query.relevant, 10),
        }
    if query.type == "no_answer":
        # "found something": any word match, or a neighbour as close as screening counts
        close = top is not None and top > similarity_bounds(index.info().model)[0]
        row["false_recall"] = {"lexical": bool(lexical), "vector": close,
                               "fused": bool(lexical) or close}  # fmt: skip
    return row


def _scores(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for route in ROUTES:
        values = {
            name: _round(metrics.mean([r["scores"][route][name] for r in rows]))
            for name in ("recall@5", *MAIN_METRICS)
        }
        flags = [r["false_recall"][route] for r in rows if "false_recall" in r]
        values["false_recall"] = _round(sum(flags) / len(flags)) if flags else None
        out[route] = values
    return out


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def _similarity(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """How cosine similarity separates answers from noise for this model: the screening score
    maps similarity onto closeness with fixed bounds, which only fit one model."""

    def spread(values: list[float]) -> dict[str, float] | None:
        if not values:
            return None
        return {
            "min": min(values),
            "median": metrics.percentile(values, 50),
            "max": max(values),
        }

    return {
        "best_relevant_item": spread(
            [r["relevant_similarity"] for r in rows if r["relevant_similarity"] is not None]
        ),
        "top_item_of_no_answer_queries": spread(
            [r["top_similarity"] for r in rows if r["type"] == "no_answer"]
        ),
    }


def _paired(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Query by query on nDCG@10: how often fusion beats, ties or loses to each route."""
    out = {}
    for route in ("lexical", "vector"):
        diffs = [
            r["scores"]["fused"]["ndcg@10"] - r["scores"][route]["ndcg@10"]
            for r in rows
            if r["scores"]["fused"]["ndcg@10"] is not None
        ]
        out[f"fused_vs_{route}"] = {
            "better": sum(d > 1e-9 for d in diffs),
            "same": sum(abs(d) <= 1e-9 for d in diffs),
            "worse": sum(d < -1e-9 for d in diffs),
        }
    return out


def regressions(report: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """Fused main metrics that fell more than MAX_REGRESSION below the baseline."""
    if baseline.get("embedder", {}).get("model") != report["embedder"]["model"]:
        raise DatasetError("the baseline was made with a different embedding model")
    failed = []
    for name in MAIN_METRICS:
        before, now = baseline["overall"]["fused"][name], report["overall"]["fused"][name]
        if before - now > MAX_REGRESSION:
            failed.append(f"{name} fell from {before:.3f} to {now:.3f}")
    return failed


def to_json(report: dict[str, Any]) -> str:
    stable = {k: v for k, v in report.items() if k != "latency_ms"}
    stable["per_query"] = [{k: v for k, v in r.items() if k != "ms"} for r in report["per_query"]]
    return json.dumps(stable, indent=1, sort_keys=True) + "\n"


def to_markdown(report: dict[str, Any]) -> str:
    def cell(value: float | None) -> str:
        return "–" if value is None else f"{value:.3f}"

    def table(scores: dict[str, Any]) -> list[str]:
        head = ("recall@5", *MAIN_METRICS, "false_recall")
        lines = ["| route | " + " | ".join(head) + " |", "|---" * (len(head) + 1) + "|"]
        for route in ROUTES:
            lines.append(f"| {route} | " + " | ".join(cell(scores[route][h]) for h in head) + " |")
        return lines

    emb = report["embedder"]
    out = [
        f"## {emb['model']} ({emb['dim']} dimensions)",
        "",
        f"Revision `{emb['revision'][:8]}`; {report['items']} demo items, "
        f"{report['queries']} queries. Filter leaks: {len(report['leaks'])}.",
        "",
        "### All queries",
        "",
        *table(report["overall"]),
        "",
        "### Hold-out queries only",
        "",
        *table(report["holdout"]),
        "",
        "### By question type (fused)",
        "",
        "| type | recall@10 | mrr | ndcg@10 |",
        "|---|---|---|---|",
    ]
    for kind, scores in report["by_type"].items():
        fused = scores["fused"]
        out.append(f"| {kind} | " + " | ".join(cell(fused[m]) for m in MAIN_METRICS) + " |")
    out += ["", "### Fusion query by query (nDCG@10)", ""]
    for name, counts in report["paired"].items():
        out.append(
            f"- {name.replace('_', ' ')}: better {counts['better']}, same {counts['same']}, "
            f"worse {counts['worse']}"
        )
    out += ["", "### Latency per query (ms)", "", "| route | p50 | p95 |", "|---|---|---|"]
    for route, values in report["latency_ms"].items():
        out.append(f"| {route} | {values['p50']} | {values['p95']} |")
    out += ["", "### Cosine similarity", "", "| | min | median | max |", "|---|---|---|---|"]
    for name, values in report["similarity"].items():
        if values:
            out.append(
                f"| {name.replace('_', ' ')} | {values['min']:.3f} | {values['median']:.3f} "
                f"| {values['max']:.3f} |"
            )
    return "\n".join(out) + "\n"
