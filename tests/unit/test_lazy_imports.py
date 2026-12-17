"""Importing the command line and the Gmail client must not load the heavy libraries.

The container's healthcheck runs `jobagent config check`; on a slow disk loading the Google
client libraries took ~15 s. Each check runs in a fresh interpreter so other tests' imports do
not count.
"""

import subprocess
import sys

import pytest

HEAVY = (
    "sqlalchemy",
    "alembic",
    "psycopg",
    "google",
    "googleapiclient",
    "google_auth_oauthlib",
    "oauthlib",
    "requests",
    "httplib2",
    "anthropic",
    "openai",
    "jieba",
    "langgraph",
    "mcp",
)


def loaded_after(statement: str) -> set[str]:
    code = (
        f"{statement}\n"
        "import sys\n"
        f"heavy = {HEAVY!r}\n"
        "names = {m.split('.')[0] for m in sys.modules}\n"
        "print(','.join(sorted(names & set(heavy))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    return set(filter(None, result.stdout.strip().split(",")))


@pytest.mark.parametrize(
    "statement",
    [
        "import jobagent.cli.main",
        "import jobagent.settings",
        "import jobagent.ingest.gmail",
        "import jobagent.services.ingest",
        "import jobagent.services.daily",
        "import jobagent.worker.main",
        "import jobagent.api.app",
    ],
)
def test_the_google_client_libraries_are_not_loaded_by_importing(statement):
    loaded = loaded_after(statement)

    assert not loaded & {
        "google",
        "googleapiclient",
        "google_auth_oauthlib",
        "oauthlib",
        "requests",
        "httplib2",
    }, loaded


@pytest.mark.parametrize("statement", ["import jobagent.cli.main", "import jobagent.settings"])
def test_the_command_line_and_settings_load_no_database_or_model_library(statement):
    assert loaded_after(statement) == set()


def test_help_and_version_do_not_load_the_database_library():
    code = (
        "from typer.testing import CliRunner\n"
        "from jobagent.cli.main import app\n"
        "r = CliRunner()\n"
        "assert r.invoke(app, ['--help']).exit_code == 0\n"
        "assert r.invoke(app, ['version']).exit_code == 0\n"
        "assert r.invoke(app, ['db', '--help']).exit_code == 0\n"
        "import sys\n"
        "print('sqlalchemy' in sys.modules, 'alembic' in sys.modules, 'google' in sys.modules)"
    )

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )

    assert result.stdout.strip() == "False False False"


def test_config_check_still_validates_and_needs_only_sqlalchemy_for_the_url():
    code = (
        "import os, sys\n"
        "os.environ['JOBAGENT_DATABASE_URL'] = 'postgresql+psycopg://u:p@db:5432/x'\n"
        "from typer.testing import CliRunner\n"
        "from jobagent.cli.main import app\n"
        "r = CliRunner().invoke(app, ['config', 'check'])\n"
        "print(r.exit_code, 'google' in sys.modules, 'alembic' in sys.modules)"
    )

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )

    assert result.stdout.strip() == "0 False False"


def test_the_gmail_module_still_works_after_a_lazy_load():
    code = (
        "import jobagent.ingest.gmail as g\n"
        "assert 'google' not in __import__('sys').modules\n"
        "assert g.InstalledAppFlow.__name__ == 'InstalledAppFlow'\n"
        "try:\n"
        "    g.credentials_from_token('not json')\n"
        "except g.GmailAuthError as exc:\n"
        "    print('auth error', 'not valid JSON' in str(exc))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )

    assert result.stdout.strip() == "auth error True"
