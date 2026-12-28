"""Experience YAML files: reading the directory and linting it (plan D4, R7).

The files are hand-written configuration, read straight from JOBAGENT_EXPERIENCE_DIR (not
through FileStore). Nothing in the directory is skipped silently: invalid file names and
unparseable YAML are errors, other files are warnings.
"""

import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import psycopg
import yaml
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from jobagent.core.experience import Document, ExperienceItem, LintIssue, lint_documents
from jobagent.retrieval.compat import check_compatible
from jobagent.retrieval.embedder import Embedder, EmbedderError, embedder_from_settings
from jobagent.retrieval.search import SearchHit, search_experience
from jobagent.retrieval.tokenize import search_text
from jobagent.services.embeddings import MAX_INDEXED_DIM, adopt_if_empty
from jobagent.settings import Settings
from jobagent.storage.db import first_line, make_engine, scrub_password
from jobagent.storage.repos import experience as repo

__all__ = [
    "EmbedderError",
    "ExperienceDatabaseError",
    "ExperienceImportError",
    "ExperienceLintError",
    "ImportResult",
    "SearchHit",
    "import_experience",
    "lint_experience",
    "load_documents",
    "search",
]

# Same spirit as FileStore keys: lowercase ASCII, so names survive any file system.
FILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*\.yaml")


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys instead of keeping the last one."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key {key!r}", key_node.start_mark
            )
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _yaml_error(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or "invalid YAML"
    where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
    return f"cannot parse YAML{where}: {problem}"


def _read(path: Path, label: str) -> tuple[Document | None, list[LintIssue]]:
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, [LintIssue(label, "file is not valid UTF-8")]
    except OSError as exc:
        return None, [LintIssue(label, f"cannot read file: {exc.strerror or exc}")]
    try:
        data = yaml.load(content, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
    except yaml.YAMLError as exc:
        return None, [LintIssue(label, _yaml_error(exc))]
    return Document(label, data), []


def load_documents(path: Path) -> tuple[list[Document], list[LintIssue]]:
    """Parse one YAML file, or every ``.yaml`` file directly inside a directory.

    Hidden files (``.DS_Store``) are ignored; other non-YAML entries and subdirectories
    produce warnings; ``.yaml`` files with non-conforming names are errors.
    """
    if path.is_file():
        document, issues = _read(path, path.name)
        return ([document] if document else []), issues
    if not path.is_dir():
        return [], [LintIssue(str(path), "experience directory or file not found")]

    documents: list[Document] = []
    issues: list[LintIssue] = []
    for entry in sorted(path.iterdir(), key=lambda p: p.name):
        name = entry.name
        if name.startswith("."):
            continue
        if entry.is_dir():
            issues.append(LintIssue(name, "subdirectory ignored", severity="warning"))
            continue
        if name.lower().endswith(".yml"):
            # An error, not a warning: experience written as .yml would otherwise be ignored.
            issues.append(LintIssue(name, "use the .yaml extension (rename .yml to .yaml)"))
            continue
        if not name.lower().endswith(".yaml"):
            issues.append(LintIssue(name, "not a .yaml file, ignored", severity="warning"))
            continue
        if not FILE_NAME.fullmatch(name):
            issues.append(
                LintIssue(
                    name,
                    "invalid file name: use lowercase a-z, 0-9, '_' and '-' with a .yaml "
                    "extension (no spaces, uppercase or non-ASCII)",
                )
            )
            continue
        document, read_issues = _read(entry, name)
        issues.extend(read_issues)
        if document:
            documents.append(document)
    return documents, issues


def _lint(path: Path, max_text_chars: int) -> tuple[list[Document], list[LintIssue]]:
    documents, issues = load_documents(path)
    if path.is_dir() and not documents and not any(i.severity == "error" for i in issues):
        issues.append(LintIssue(str(path), "no .yaml files found"))
    return documents, issues + lint_documents(documents, max_text_chars)


def lint_experience(path: Path, max_text_chars: int) -> list[LintIssue]:
    """Every problem in the experience file or directory, errors and warnings."""
    return _lint(path, max_text_chars)[1]


# --- import --------------------------------------------------------------------------------


class ExperienceLintError(Exception):
    """Lint found errors; nothing was imported."""

    def __init__(self, issues: list[LintIssue]) -> None:
        errors = [i for i in issues if i.severity == "error"]
        super().__init__(f"{len(errors)} lint error(s); nothing was imported")
        self.issues = issues


class ExperienceDatabaseError(Exception):
    """A database operation failed. One line, never contains the password."""


class ExperienceImportError(ExperienceDatabaseError):
    """The import failed and was rolled back."""


@dataclass(frozen=True)
class ImportResult:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    deactivated: int = 0
    deleted: int = 0
    embedded: int = 0
    warnings: tuple[LintIssue, ...] = ()


def content_hash(item: ExperienceItem, search_text: str) -> str:
    """Hash of everything stored for the item, so any change (including a tokenizer or
    lexicon change that alters search_text) is detected."""
    payload = json.dumps(
        {"item": item.model_dump(mode="json"), "search_text": search_text},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def embedding_input(item: ExperienceItem) -> str:
    """The text that is embedded; only a change to it requires a new vector."""
    return item.text


def import_experience(
    path: Path,
    settings: Settings,
    *,
    embedder: Embedder | None = None,
    engine: Engine | None = None,
) -> ImportResult:
    """Lint, then upsert every item in one transaction (spec section 3, plan D4).

    Items whose embedding input changed (or that have no vector yet) are embedded in
    batches before the write transaction opens; items removed from the YAML are deactivated
    when a resume, requirement match or screening cites them, and deleted otherwise. Any
    failure leaves the database as it was.
    """
    documents, issues = _lint(path, settings.experience_max_text_chars)
    if any(i.severity == "error" for i in issues):
        raise ExperienceLintError(issues)
    items = [ExperienceItem.model_validate(raw) for doc in documents for raw in doc.data]

    embedder = embedder or embedder_from_settings(settings)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        # 1. Read what is stored (short read; no transaction stays open). Refuse early if the
        # vectors there belong to another model: new ones must not be mixed in.
        current = embedder.info()
        if current.dim > MAX_INDEXED_DIM:
            raise ExperienceImportError(
                f"{current.model} has {current.dim} dimensions; the vector index supports at most "
                f"{MAX_INDEXED_DIM}. Nothing was imported."
            )
        with engine.begin() as conn:
            check_compatible(conn, current)
            stored = repo.load_stored(conn)
        plan = _plan(stored, items)
        # 2. Embed outside any transaction: the embedder may take minutes.
        to_embed = [p.item for p in plan.rows if p.needs_vector]
        vectors = embedder.embed([embedding_input(i) for i in to_embed]) if to_embed else []
        vector_by_id = {i.id: v for i, v in zip(to_embed, vectors, strict=True)}
        if to_embed and embedder.info() != current:
            raise ExperienceImportError(
                "the embedder changed during the import; nothing was imported, run it again"
            )
        # 3. Write everything in one transaction, provided nothing changed meanwhile.
        with engine.begin() as conn:
            # Serialize the re-check and the writes: under READ COMMITTED another import
            # could otherwise commit between them. Fail fast instead of queueing.
            if not repo.try_import_lock(conn):
                raise ExperienceImportError(
                    "another experience import is running; nothing was imported, try again "
                    "when it has finished"
                )
            if repo.load_stored(conn) != stored:
                raise ExperienceImportError(
                    "experience items changed during the import; nothing was imported, run it again"
                )
            adopt_if_empty(conn, current)
            check_compatible(conn, current)  # a rebuild may have committed meanwhile
            result = _write(conn, plan, vector_by_id, stored, items)
    except (SQLAlchemyError, psycopg.Error) as exc:
        orig = exc.orig if isinstance(exc, DBAPIError) else exc
        detail = scrub_password(first_line(str(orig)), settings.database_url)
        raise ExperienceImportError(f"database error, nothing was imported: {detail}") from None
    finally:
        if own_engine:
            engine.dispose()
    return replace(result, warnings=tuple(issues))


@dataclass(frozen=True)
class _PlannedRow:
    item: ExperienceItem
    search_text: str
    content_hash: str
    needs_vector: bool


@dataclass(frozen=True)
class _Plan:
    rows: list[_PlannedRow]
    added: int
    updated: int
    unchanged: int


def _plan(stored: dict[str, repo.StoredItem], items: list[ExperienceItem]) -> _Plan:
    rows = []
    counts = {"added": 0, "updated": 0, "unchanged": 0}
    for item in items:
        text = search_text(item.org, item.text, " ".join(item.tags))
        digest = content_hash(item, text)
        old = stored.get(item.id)
        if old and old.content_hash == digest and old.active and old.has_embedding:
            counts["unchanged"] += 1
            continue
        counts["updated" if old else "added"] += 1
        needs_vector = old is None or not old.has_embedding or old.text != embedding_input(item)
        rows.append(_PlannedRow(item, text, digest, needs_vector))
    return _Plan(rows, **counts)


def _write(
    conn: Connection,
    plan: _Plan,
    vector_by_id: dict[str, list[float]],
    stored: dict[str, repo.StoredItem],
    items: list[ExperienceItem],
) -> ImportResult:
    for row in plan.rows:
        repo.upsert(
            conn,
            row.item,
            search_text=row.search_text,
            content_hash=row.content_hash,
            embedding=vector_by_id.get(row.item.id),
        )
    removed = set(stored) - {item.id for item in items}
    cited = repo.referenced_ids(conn, removed)
    newly_inactive = {i for i in cited if stored[i].active}
    repo.deactivate(conn, newly_inactive)
    repo.delete_items(conn, removed - cited)
    return ImportResult(
        added=plan.added,
        updated=plan.updated,
        unchanged=plan.unchanged,
        deactivated=len(newly_inactive),
        deleted=len(removed - cited),
        embedded=len(vector_by_id),
    )


def search(
    settings: Settings,
    query: str,
    *,
    tags: list[str] | None = None,
    k: int = 10,
    include_private: bool = False,
    embedder: Embedder | None = None,
    engine: Engine | None = None,
) -> list[SearchHit]:
    """search_experience with configuration applied: demo mode never returns private items."""
    include_private = include_private and not settings.demo_mode
    embedder = embedder or embedder_from_settings(settings)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            return search_experience(
                conn, embedder, query, tags=tags, k=k, include_private=include_private
            )
    except (SQLAlchemyError, psycopg.Error) as exc:
        orig = exc.orig if isinstance(exc, DBAPIError) else exc
        detail = scrub_password(first_line(str(orig)), settings.database_url)
        raise ExperienceDatabaseError(f"database error: {detail}") from None
    finally:
        if own_engine:
            engine.dispose()
