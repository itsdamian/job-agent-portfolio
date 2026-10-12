"""Experience YAML files: reading the directory and linting it (plan D4, R7).

The files are hand-written configuration, read straight from JOBAGENT_EXPERIENCE_DIR (not
through FileStore). Nothing in the directory is skipped silently: invalid file names and
unparseable YAML are errors, other files are warnings.
"""

import re
from pathlib import Path
from typing import Any

import yaml

from jobagent.core.experience import Document, LintIssue, lint_documents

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
        if not name.lower().endswith(".yaml"):
            hint = " (rename .yml to .yaml)" if name.lower().endswith(".yml") else ""
            issues.append(LintIssue(name, f"not a .yaml file, ignored{hint}", severity="warning"))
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


def lint_experience(path: Path, max_text_chars: int) -> list[LintIssue]:
    """Every problem in the experience file or directory, errors and warnings."""
    documents, issues = load_documents(path)
    if path.is_dir() and not documents and not any(i.severity == "error" for i in issues):
        issues.append(LintIssue(str(path), "no .yaml files found"))
    return issues + lint_documents(documents, max_text_chars)
