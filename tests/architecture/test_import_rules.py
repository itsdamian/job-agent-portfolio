"""Architecture rules (plan D1) checked by running lint-imports in a subprocess.

Each violation test copies the package and the import-linter config into a temporary
directory, injects one offending import there, and runs lint-imports against the copy,
so the repository itself is never modified.
"""

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LINT_IMPORTS = Path(sys.executable).with_name("lint-imports")
CONFIG = tomllib.loads((REPO / "pyproject.toml").read_text())["tool"]["importlinter"]
CONTRACT_NAMES = {c["id"]: c["name"] for c in CONFIG["contracts"]}


def run_lint_imports(project: Path, pythonpath: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(pythonpath), "COLUMNS": "300"}
    return subprocess.run(
        [str(LINT_IMPORTS), "--no-cache", "--no-logo"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def broken_contracts(output: str) -> set[str]:
    names = {re.sub(r"\s+BROKEN$", "", line) for line in output.splitlines()}
    return {cid for cid, name in CONTRACT_NAMES.items() if name in names}


@pytest.fixture
def project_copy(tmp_path: Path) -> Path:
    shutil.copytree(REPO / "src", tmp_path / "src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(REPO / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "tests" / "architecture").mkdir(parents=True)
    shutil.copy(REPO / "tests" / "__init__.py", tmp_path / "tests" / "__init__.py")
    for name in ("__init__.py", "allowlist_contract.py"):
        shutil.copy(
            REPO / "tests" / "architecture" / name, tmp_path / "tests" / "architecture" / name
        )
    return tmp_path


def inject(project: Path, module: str, line: str) -> Path:
    """Append an import to jobagent.<module> (a package's __init__ or a plain module).

    An empty module name means the root package, jobagent/__init__.py.
    """
    base = project / "src" / "jobagent" / Path(*module.split(".") if module else ())
    target = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
    original = target.read_text()
    target.write_text(original + f"\n{line}\n")
    return target


def test_repository_satisfies_all_contracts():
    result = run_lint_imports(REPO, REPO / "src")

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Contracts: {len(CONTRACT_NAMES)} kept, 0 broken." in result.stdout


VIOLATIONS = [
    # (contract id, module that imports, offending import)
    ("root", "", "import jobagent.storage"),
    ("root", "", "from jobagent import core"),
    ("root", "", "from . import settings"),
    ("root", "", "import pydantic"),
    ("core", "core", "import jobagent.settings"),
    ("core", "core", "from jobagent.storage import x"),
    ("core", "core", "import sqlalchemy"),
    ("core", "core", "import httpx.client"),
    ("settings", "settings", "import jobagent.core"),
    ("llm", "llm", "import jobagent.storage"),
    ("storage", "storage", "import jobagent.llm"),
    ("render", "render", "import jobagent.storage"),
    ("retrieval", "retrieval", "import jobagent.llm"),
    ("ingest", "ingest", "import jobagent.retrieval"),
    ("agents", "agents", "import jobagent.services"),
    ("agents", "agents", "import jobagent.ingest"),
    ("services", "services", "import jobagent.api"),
    ("services", "services", "import jobagent.embedder_service"),
    ("entrypoints", "api", "import jobagent.storage"),
    ("entrypoints", "worker", "import jobagent.agents"),
    ("entrypoints", "mcp", "import jobagent.llm"),
    ("entrypoints", "api", "import jobagent.cli"),
    ("cli", "cli", "import jobagent.storage"),
    ("eval", "eval", "import jobagent.agents"),
    ("embedder-service", "embedder_service", "import jobagent.storage"),
    ("langgraph", "services", "import langgraph.graph"),
    ("langgraph", "settings", "from langgraph.checkpoint.postgres import PostgresSaver"),
    ("llm-sdks", "agents", "import anthropic"),
    ("llm-sdks", "api", "from openai import OpenAI"),
]


@pytest.mark.parametrize(
    ("contract", "module", "line"),
    VIOLATIONS,
    ids=[f"{c}:{m}:{line}" for c, m, line in VIOLATIONS],
)
def test_each_violation_breaks_its_contract_and_removal_fixes_it(
    project_copy, contract, module, line
):
    target = inject(project_copy, module, line)

    result = run_lint_imports(project_copy, project_copy / "src")

    assert result.returncode == 1, result.stdout + result.stderr
    assert broken_contracts(result.stdout) == {contract}, result.stdout
    assert "is not allowed" in result.stdout

    target.write_text(target.read_text().replace(f"\n{line}\n", ""))
    result = run_lint_imports(project_copy, project_copy / "src")

    assert result.returncode == 0, result.stdout + result.stderr


ALLOWED = [
    ("", "import importlib.metadata\nfrom typing import Final"),
    ("core", "import json\nfrom pydantic import BaseModel"),
    ("llm", "import anthropic\nimport openai\nimport jobagent.core"),
    ("agents", "import langgraph.graph\nimport jobagent.render\nimport jobagent.retrieval"),
    ("services", "import jobagent.agents\nimport jobagent.ingest"),
    ("api", "import fastapi\nimport jobagent.services"),
    ("cli", "import jobagent.mcp\nimport jobagent.eval"),
]


@pytest.mark.parametrize(("module", "lines"), ALLOWED, ids=[m or "root" for m, _ in ALLOWED])
def test_allowed_imports_keep_all_contracts(project_copy, module, lines):
    inject(project_copy, module, lines)

    result = run_lint_imports(project_copy, project_copy / "src")

    assert result.returncode == 0, result.stdout + result.stderr


def test_every_top_level_module_is_covered_by_a_layer_contract():
    covered = {
        source
        for contract in CONFIG["contracts"]
        if contract["type"] == "allowlist"
        for source in contract["source_modules"]
    }
    package = REPO / "src" / "jobagent"
    top_level = {
        f"jobagent.{p.name}" for p in package.iterdir() if (p / "__init__.py").is_file()
    } | {f"jobagent.{p.stem}" for p in package.glob("*.py") if p.name != "__init__.py"}
    top_level.add("jobagent")

    assert top_level - covered == set()
