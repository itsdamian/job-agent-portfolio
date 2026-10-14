"""Prompt loader (Task 31): hashes must be git's own blob ids, stable until the file changes."""

import os
import subprocess
from pathlib import Path

import pytest

from jobagent.llm import (
    DataBlock,
    FakeProvider,
    Instruction,
    Prompt,
    PromptFormatError,
    PromptLibrary,
    PromptNotFoundError,
    prompt_library,
)
from jobagent.llm.base import DATA_NOTICE
from jobagent.llm.prompts import MAX_PROMPT_BYTES, git_blob_hash
from jobagent.settings import LLMSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
TEXT = "You extract requirements from a job description.\nReturn JSON only.\n"


def git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.test",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.test",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path) -> Path:
    git(tmp_path, "init", "-q")
    (tmp_path / "prompts").mkdir()
    return tmp_path


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def write(repo: Path, name: str, text: str = TEXT) -> Path:
    path = repo / "prompts" / f"{name}.md"
    path.write_bytes(text.encode("utf-8"))
    return path


def library(repo: Path) -> PromptLibrary:
    return PromptLibrary(repo / "prompts")


# --- the hash is git's -----------------------------------------------------------------------


def test_hash_equals_git_hash_object(repo):
    path = write(repo, "parse_jd")

    assert library(repo).load("parse_jd").git_hash == git(repo, "hash-object", str(path))


def test_hash_equals_the_blob_id_in_the_commit(repo):
    write(repo, "parse_jd")
    commit(repo, "add prompt")

    loaded = library(repo).load("parse_jd")

    assert loaded.git_hash == git(repo, "rev-parse", "HEAD:prompts/parse_jd.md")
    assert loaded.git_hash == git(repo, "ls-tree", "HEAD", "prompts/parse_jd.md").split()[2]


def test_hash_does_not_change_when_other_commits_leave_the_file_alone(repo):
    write(repo, "parse_jd")
    commit(repo, "add prompt")
    before = library(repo).load("parse_jd").git_hash

    write(repo, "fit", "Another prompt.\n")
    commit(repo, "add another prompt")
    (repo / "notes.txt").write_text("unrelated")
    commit(repo, "unrelated change")

    assert library(repo).load("parse_jd").git_hash == before
    assert before == git(repo, "rev-parse", "HEAD:prompts/parse_jd.md")


def test_hash_changes_with_an_edit_even_before_it_is_committed(repo):
    write(repo, "parse_jd")
    commit(repo, "add prompt")
    before = library(repo).load("parse_jd").git_hash

    write(repo, "parse_jd", TEXT + "One more rule.\n")
    uncommitted = library(repo).load("parse_jd").git_hash
    commit(repo, "edit prompt")

    assert uncommitted != before
    assert uncommitted == git(repo, "rev-parse", "HEAD:prompts/parse_jd.md")


def test_the_git_log_of_the_file_matches_the_hash_history(repo):
    write(repo, "parse_jd", "v1\n")
    commit(repo, "v1")
    h1 = library(repo).load("parse_jd").git_hash
    write(repo, "parse_jd", "v2\n")
    commit(repo, "v2")
    h2 = library(repo).load("parse_jd").git_hash

    commits = git(repo, "log", "--format=%H", "--", "prompts/parse_jd.md").splitlines()
    blobs = [git(repo, "rev-parse", f"{c}:prompts/parse_jd.md") for c in commits]

    assert blobs == [h2, h1]  # newest first


def test_crlf_files_hash_like_the_lf_blob_git_stores(repo):
    lf = write(repo, "parse_jd", "line one\nline two\n")
    expected = git(repo, "hash-object", str(lf))
    write(repo, "crlf", "line one\r\nline two\r\n")

    loaded = library(repo).load("crlf")

    assert loaded.git_hash == expected
    assert loaded.text == "line one\nline two\n"


def test_git_blob_hash_known_values():
    # `printf '' | git hash-object --stdin` and `printf 'hello\n' | git hash-object --stdin`
    assert git_blob_hash(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert git_blob_hash(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_non_ascii_prompts_hash_like_git(repo):
    path = write(repo, "zh", "請只回傳 JSON。\n")

    assert library(repo).load("zh").git_hash == git(repo, "hash-object", str(path))


def test_the_repositorys_own_prompts_match_git():
    """Every prompt committed in this repository hashes like git's blob for HEAD."""
    names = PromptLibrary(REPO_ROOT / "prompts").names()
    if not (REPO_ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    for name in names:
        tracked = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "--error-unmatch", f"prompts/{name}.md"],
            capture_output=True,
        )
        if tracked.returncode != 0:
            continue  # not committed yet
        diff = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "diff", "--quiet", "HEAD", "--", f"prompts/{name}.md"]
        )
        if diff.returncode != 0:
            continue  # edited since the last commit
        head = git(REPO_ROOT, "rev-parse", f"HEAD:prompts/{name}.md")
        assert PromptLibrary(REPO_ROOT / "prompts").load(name).git_hash == head, name


# --- what a prompt is --------------------------------------------------------------------------


def test_load_returns_name_file_text_and_trace_label(repo):
    write(repo, "parse_jd")

    loaded = library(repo).load("parse_jd")

    assert (loaded.name, loaded.file, loaded.text) == ("parse_jd", "parse_jd.md", TEXT)
    assert loaded.trace_label == f"parse_jd.md@{loaded.git_hash}"
    assert len(loaded.git_hash) == 40


def test_system_prompt_declares_that_data_blocks_are_not_instructions(repo):
    write(repo, "parse_jd")

    system = library(repo).load("parse_jd").system

    assert system.startswith(TEXT.rstrip())
    assert system.endswith(DATA_NOTICE)
    assert system.count(DATA_NOTICE) == 1


def test_a_prompt_that_already_carries_the_notice_is_not_doubled(repo):
    write(repo, "parse_jd", f"Rules.\n\n{DATA_NOTICE}\n")

    assert library(repo).load("parse_jd").system.count(DATA_NOTICE) == 1


def test_the_system_prompt_does_not_change_the_hash(repo):
    write(repo, "parse_jd")
    loaded = library(repo).load("parse_jd")

    assert loaded.git_hash == git_blob_hash(TEXT.encode())
    assert loaded.text == TEXT


def test_system_prompt_goes_to_the_provider_with_exactly_one_notice(repo):
    write(repo, "parse_jd")
    prompt = library(repo).load("parse_jd")
    fake = FakeProvider()

    from pydantic import BaseModel

    class Out(BaseModel):
        ok: bool

    fake.register(Out(ok=True))
    fake.structured(
        prompt.system, [Instruction("go"), DataBlock("jd", "text")], Out, model="m", max_tokens=5
    )

    assert fake.calls[0].system.count(DATA_NOTICE) == 1


def test_loading_twice_gives_equal_prompts(repo):
    write(repo, "parse_jd")

    assert library(repo).load("parse_jd") == library(repo).load("parse_jd")


def test_names_lists_valid_prompt_files_sorted(repo):
    write(repo, "fit")
    write(repo, "parse_jd")
    (repo / "prompts" / "README.md").write_text("docs")
    (repo / "prompts" / "Bad-Name.md").write_text("x")
    (repo / "prompts" / "notes.txt").write_text("x")
    (repo / "prompts" / "sub").mkdir()
    (repo / "prompts" / "sub.md").mkdir()

    assert library(repo).names() == ["fit", "parse_jd"]


# --- bad input ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "",
        "../etc/passwd",
        "a/b",
        "a.md",
        "Parse",
        "parse-jd",
        "1abc",
        "a b",
        "x" * 65,
        "..",
        "\x00",
    ],
)
def test_bad_names_are_rejected_before_touching_the_disk(repo, name):
    with pytest.raises(PromptFormatError, match="lowercase"):
        library(repo).load(name)


def test_non_string_name_is_rejected(repo):
    with pytest.raises(PromptFormatError):
        library(repo).load(None)  # type: ignore[arg-type]


def test_missing_prompt(repo):
    with pytest.raises(PromptNotFoundError, match="no prompt named 'nope'") as caught:
        library(repo).load("nope")

    assert str(repo) not in str(caught.value)


def test_missing_directory(tmp_path):
    with pytest.raises(PromptNotFoundError, match="directory does not exist"):
        PromptLibrary(tmp_path / "nowhere").names()
    with pytest.raises(PromptNotFoundError):
        PromptLibrary(tmp_path / "nowhere").load("fit")


def test_a_directory_named_like_a_prompt_is_not_a_prompt(repo):
    (repo / "prompts" / "fit.md").mkdir()

    with pytest.raises(PromptNotFoundError):
        library(repo).load("fit")


def test_symlinks_are_not_followed(repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret outside the prompts directory")
    link = repo / "prompts" / "fit.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")

    with pytest.raises(PromptNotFoundError):
        library(repo).load("fit")


@pytest.mark.parametrize("text", ["", "   \n\t\n"])
def test_empty_prompt_is_rejected(repo, text):
    write(repo, "fit", text)

    with pytest.raises(PromptFormatError, match="empty"):
        library(repo).load("fit")


def test_non_utf8_prompt_is_rejected(repo):
    (repo / "prompts" / "fit.md").write_bytes(b"\xff\xfe\x00bad")

    with pytest.raises(PromptFormatError, match="not UTF-8"):
        library(repo).load("fit")


def test_oversized_prompt_is_rejected(repo):
    write(repo, "fit", "a" * (MAX_PROMPT_BYTES + 1))

    with pytest.raises(PromptFormatError, match="larger than"):
        library(repo).load("fit")
    write(repo, "ok", "a" * MAX_PROMPT_BYTES)
    assert library(repo).load("ok").text


# --- settings ----------------------------------------------------------------------------------


def test_library_comes_from_the_settings(repo):
    write(repo, "parse_jd")
    settings = LLMSettings(prompts_dir=repo / "prompts")

    assert prompt_library(settings).load("parse_jd").text == TEXT


def test_default_prompts_dir_is_relative_and_overridable(monkeypatch):
    monkeypatch.delenv("JOBAGENT_PROMPTS_DIR", raising=False)
    assert LLMSettings().prompts_dir == Path("prompts")
    monkeypatch.setenv("JOBAGENT_PROMPTS_DIR", "/srv/prompts")
    assert LLMSettings().prompts_dir == Path("/srv/prompts")


def test_prompt_dataclass_is_immutable():
    prompt = Prompt("a", "a.md", "t", "h")
    with pytest.raises(AttributeError):
        prompt.text = "x"  # type: ignore[misc]
