from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.core.experience import LintIssue
from jobagent.services.experience import lint_experience, load_documents

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"

VALID = """\
- id: demo-kafka-events
  kind: achievement
  org: Demo Freight Co.
  period_start: 2020-10
  text: Introduced Kafka to stream shipment events.
  tags: [kafka]
"""


@pytest.fixture
def exp_dir(tmp_path: Path) -> Path:
    d = tmp_path / "experience"
    d.mkdir()
    return d


def errors(issues: list[LintIssue]) -> list[LintIssue]:
    return [i for i in issues if i.severity == "error"]


def test_valid_directory_has_no_issues(exp_dir):
    (exp_dir / "work.yaml").write_text(VALID)
    (exp_dir / "skills_2024-v2.yaml").write_text(VALID.replace("demo-kafka", "demo-other"))

    assert lint_experience(exp_dir, 300) == []


@pytest.mark.parametrize(
    "name", ["經歷.yaml", "my work.yaml", "Work.yaml", "work.YAML", "_work.yaml", "café.yaml"]
)
def test_non_conforming_file_names_are_errors(exp_dir, name):
    (exp_dir / name).write_text(VALID)

    issues = lint_experience(exp_dir, 300)

    assert issues[0] == LintIssue(
        name,
        "invalid file name: use lowercase a-z, 0-9, '_' and '-' with a .yaml extension "
        "(no spaces, uppercase or non-ASCII)",
    )
    assert errors(issues)


def test_unparseable_yaml_is_an_error_with_line(exp_dir):
    (exp_dir / "work.yaml").write_text("- id: a-b\n  kind: [role\n")

    issues = lint_experience(exp_dir, 300)

    assert len(issues) == 1
    assert issues[0].file == "work.yaml"
    assert issues[0].message.startswith("cannot parse YAML at line")


def test_duplicate_yaml_key_is_an_error(exp_dir):
    (exp_dir / "work.yaml").write_text(VALID + "  text: Overwritten silently otherwise.\n")

    [issue] = lint_experience(exp_dir, 300)

    assert issue.file == "work.yaml"
    assert "duplicate key 'text'" in issue.message
    assert "line 7" in issue.message


def test_non_utf8_file_is_an_error(exp_dir):
    (exp_dir / "work.yaml").write_bytes("- id: 測試\n".encode("big5"))

    assert lint_experience(exp_dir, 300) == [LintIssue("work.yaml", "file is not valid UTF-8")]


def test_yaml_tags_are_not_executed(exp_dir):
    (exp_dir / "work.yaml").write_text("- !!python/object/apply:os.system ['echo hi']\n")

    [issue] = lint_experience(exp_dir, 300)

    assert issue.message.startswith("cannot parse YAML")


def test_other_files_are_warnings_yml_is_an_error_and_hidden_files_ignored(exp_dir):
    (exp_dir / "work.yaml").write_text(VALID)
    (exp_dir / "notes.txt").write_text("x")
    (exp_dir / "old.yml").write_text(VALID)
    (exp_dir / ".DS_Store").write_bytes(b"\x00")
    (exp_dir / "archive").mkdir()

    issues = lint_experience(exp_dir, 300)

    assert issues == [
        LintIssue("archive", "subdirectory ignored", severity="warning"),
        LintIssue("notes.txt", "not a .yaml file, ignored", severity="warning"),
        LintIssue("old.yml", "use the .yaml extension (rename .yml to .yaml)"),
    ]


def test_missing_directory_is_an_error(tmp_path):
    issues = lint_experience(tmp_path / "nope", 300)

    assert [i.message for i in issues] == ["experience directory or file not found"]


def test_empty_directory_is_an_error(exp_dir):
    assert [i.message for i in lint_experience(exp_dir, 300)] == ["no .yaml files found"]


def test_single_file_path_is_linted(exp_dir):
    path = exp_dir / "work.yaml"
    path.write_text(VALID)

    documents, issues = load_documents(path)

    assert issues == []
    assert [d.file for d in documents] == ["work.yaml"]


def test_errors_in_several_files_are_all_reported(exp_dir):
    (exp_dir / "a.yaml").write_text(VALID)
    (exp_dir / "b.yaml").write_text(VALID)  # duplicate id
    (exp_dir / "c.yaml").write_text("- [broken\n")
    (exp_dir / "Bad Name.yaml").write_text(VALID)

    files = {i.file for i in errors(lint_experience(exp_dir, 300))}

    assert files == {"Bad Name.yaml", "b.yaml", "c.yaml"}


def test_demo_seed_passes_lint():
    assert lint_experience(DEMO_SEED, 300) == []


def test_demo_seed_has_the_promised_shape():
    [document], _ = load_documents(DEMO_SEED)
    items = document.data
    text = " ".join(i["text"] for i in items).lower()

    assert 35 <= len(items) <= 45
    assert sum(i.get("status") == "in_progress" for i in items) >= 2
    assert sum(i.get("visibility") == "private" for i in items) >= 2
    for term in ("kafka", "rabbitmq", "celery", "非同步佇列", "fastapi", "postgresql", "react"):
        assert term in text, term
    assert any("devops" in i["tags"] for i in items)


# --- CLI ----------------------------------------------------------------------------------

runner = CliRunner()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("DATABASE_URL", "EXPERIENCE_DIR", "EXPERIENCE_MAX_TEXT_CHARS"):
        monkeypatch.delenv(f"JOBAGENT_{name}", raising=False)


def test_cli_lint_ok_without_database_url(exp_dir):
    (exp_dir / "work.yaml").write_text(VALID)

    result = runner.invoke(app, ["experience", "lint", str(exp_dir)])

    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("OK: ")


def test_cli_lint_uses_experience_dir_setting(exp_dir, monkeypatch):
    (exp_dir / "Bad.yaml").write_text(VALID)
    monkeypatch.setenv("JOBAGENT_EXPERIENCE_DIR", str(exp_dir))

    result = runner.invoke(app, ["experience", "lint"])

    assert result.exit_code == 1
    assert "error: Bad.yaml: invalid file name" in result.stderr


def test_cli_lint_lists_every_error_with_file_and_id(exp_dir):
    (exp_dir / "work.yaml").write_text(
        VALID.replace("Introduced Kafka", "Introduced Kafka to 6 services")
        + "- id: Bad\n  kind: role\n  text: x\n  tags: [x]\n"
    )

    result = runner.invoke(app, ["experience", "lint", str(exp_dir)])

    assert result.exit_code == 1
    assert "error: work.yaml: demo-kafka-events: text mentions '6'" in result.stderr
    assert "error: work.yaml: Bad: id must be lowercase" in result.stderr
    assert "error: work.yaml: Bad: org is required for kind 'role'" not in result.stderr
    assert result.stderr.strip().endswith("error(s), 0 warning(s)")


def test_cli_lint_warnings_do_not_fail(exp_dir):
    (exp_dir / "work.yaml").write_text(VALID)
    (exp_dir / "readme.md").write_text("x")

    result = runner.invoke(app, ["experience", "lint", str(exp_dir)])

    assert result.exit_code == 0
    assert "warning: readme.md: not a .yaml file, ignored" in result.stdout
    assert "(1 warning(s))" in result.stdout


def test_cli_lint_respects_max_text_chars(exp_dir, monkeypatch):
    (exp_dir / "work.yaml").write_text(VALID)
    monkeypatch.setenv("JOBAGENT_EXPERIENCE_MAX_TEXT_CHARS", "50")

    assert runner.invoke(app, ["experience", "lint", str(exp_dir)]).exit_code == 0
    (exp_dir / "work.yaml").write_text(VALID.replace("events.", "events and more words here."))
    result = runner.invoke(app, ["experience", "lint", str(exp_dir)])

    assert result.exit_code == 1
    assert "(max 50)" in result.stderr


def test_cli_lint_bad_setting_is_one_line(monkeypatch):
    monkeypatch.setenv("JOBAGENT_EXPERIENCE_MAX_TEXT_CHARS", "5")

    result = runner.invoke(app, ["experience", "lint"])

    assert result.exit_code == 1
    assert len(result.stderr.strip().splitlines()) == 1
    assert "JOBAGENT_EXPERIENCE_MAX_TEXT_CHARS" in result.stderr


def test_cli_lint_demo_seed():
    result = runner.invoke(app, ["experience", "lint", str(DEMO_SEED)])

    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("name", ["work.yml", "Work.YML"])
def test_yml_extension_fails_lint(exp_dir, name):
    (exp_dir / name).write_text(VALID)

    issues = lint_experience(exp_dir, 300)

    assert errors(issues) == [LintIssue(name, "use the .yaml extension (rename .yml to .yaml)")]
