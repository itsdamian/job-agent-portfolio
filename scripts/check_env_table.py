"""The environment table in README.md must list exactly what the program reads (spec R7.4).

"What the program reads": every field of the settings classes, every JOBAGENT_* and *_API_KEY
name in the source, and every one docker-compose.yml passes on. The variables of setup.sh
(JOBAGENT_SETUP_*) are documented in docs/setup.md instead.
"""

import re
import sys
from pathlib import Path

from pydantic_settings import BaseSettings

from jobagent import settings

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"\b(?:JOBAGENT_[A-Z0-9_]*[A-Z0-9]|ANTHROPIC_API_KEY|OPENAI_API_KEY)\b(?!_)")


def read_by_the_program() -> set[str]:
    names: set[str] = set()
    for value in vars(settings).values():
        if (
            isinstance(value, type)
            and issubclass(value, BaseSettings)
            and value is not BaseSettings
        ):
            prefix = value.model_config.get("env_prefix", "")
            for field, info in value.model_fields.items():
                alias = info.validation_alias
                names.add(alias if isinstance(alias, str) else f"{prefix}{field}".upper())
    sources = [*(ROOT / "src").rglob("*.py"), ROOT / "docker-compose.yml"]
    for path in sources:
        names.update(NAME.findall(path.read_text(encoding="utf-8")))
    return {n for n in names if not n.startswith("JOBAGENT_SETUP_")}


def in_the_readme(text: str) -> set[str]:
    """The names in the first column of the table rows."""
    return set(re.findall(r"^\| `([A-Z][A-Z0-9_]+)` \|", text, flags=re.MULTILINE))


def main() -> int:
    program = read_by_the_program()
    table = in_the_readme((ROOT / "README.md").read_text(encoding="utf-8"))
    # the table may also list variables that only docker compose uses
    table = {n for n in table if NAME.fullmatch(n)}
    for name in sorted(program - table):
        print(f"README.md does not list {name}", file=sys.stderr)
    for name in sorted(table - program):
        print(f"README.md lists {name}, which nothing reads", file=sys.stderr)
    return 1 if program != table else 0


if __name__ == "__main__":
    sys.exit(main())
