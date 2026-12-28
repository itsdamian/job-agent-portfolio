"""The README check must notice a variable that is missing or that nothing reads."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "check_env_table", REPO / "scripts/check_env_table.py"
)
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_the_readme_lists_exactly_what_is_read():
    assert check.main() == 0


def test_a_missing_and_an_extra_row_are_reported(tmp_path, monkeypatch, capsys):
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    readme = readme.replace("| `JOBAGENT_DEMO_MODE` |", "| `JOBAGENT_NO_SUCH_THING` |")
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    for name in ("src", "docker-compose.yml"):
        (tmp_path / name).symlink_to(REPO / name)
    monkeypatch.setattr(check, "ROOT", tmp_path)

    assert check.main() == 1
    err = capsys.readouterr().err
    assert "does not list JOBAGENT_DEMO_MODE" in err
    assert "JOBAGENT_NO_SUCH_THING, which nothing reads" in err
