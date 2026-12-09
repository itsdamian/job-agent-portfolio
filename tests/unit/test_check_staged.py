"""scripts/check_staged.sh blocks secret-bearing files and lets normal ones through."""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_staged.sh"


def run(*paths: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(SCRIPT), *paths], capture_output=True, text=True, check=False)


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".envrc",
        ".env.production",
        "./.env",
        "a/.ENV",
        "x/.env/foo",
        "data/experience.yaml",
        "Data/x",
        "DATA/x",
        "data/履歷.md",
        "data/gmail_token.json",
        "gmail_token.json",
        "Token.JSON",
        "token.json.bak",
        "gmail_token.pickle",
        "secrets.json",
        "service-account.json",
        "config/credentials.json",
        "client_secret_123.apps.googleusercontent.com.json",
        "client_secret.json",
        "service_credentials.json",
    ],
)
def test_blocks(path: str) -> None:
    result = run(path)
    assert result.returncode == 1
    assert path in result.stderr


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "src/jobagent/settings.py",
        "README.md",
        "seed/demo/experience.yaml",
        "frontend/package.json",
        "src/jobagent/data/loader.py",
        "docs/data/notes.md",
    ],
)
def test_allows(path: str) -> None:
    assert run(path).returncode == 0


def test_one_bad_file_blocks_the_batch() -> None:
    assert run("README.md", ".env").returncode == 1


def test_staged_mode_in_a_real_repo(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "ok.txt").write_text("x")
    (tmp_path / ".env").write_text("K=v")
    git("add", "ok.txt")
    assert subprocess.run([str(SCRIPT)], cwd=tmp_path, capture_output=True).returncode == 0
    git("add", "-f", ".env")
    assert subprocess.run([str(SCRIPT)], cwd=tmp_path, capture_output=True).returncode == 1


def test_staged_mode_blocks_a_non_ascii_path(tmp_path: Path) -> None:
    """git quotes non-ASCII names unless told not to; the script must still see them."""

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "履歷.md").write_text("x")
    git("add", "-f", "data/履歷.md")
    result = subprocess.run(
        [str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert result.returncode == 1
    assert "履歷.md" in result.stderr
