"""Preference YAML -> job_preference on a real database: the database wins."""

from pathlib import Path

import psycopg
import pytest
from typer.testing import CliRunner

from jobagent.cli import main as cli_main
from jobagent.cli.main import app
from jobagent.core.preference import JobPreference
from jobagent.services import database
from jobagent.services import preference as svc
from jobagent.settings import Settings
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO = REPO / "seed" / "demo" / "preference.yaml"
runner = CliRunner()


@pytest.fixture
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def settings(db_url: str) -> Settings:
    return Settings(database_url=db_url, preference_file=DEMO)


@pytest.fixture
def cli_env(db_url, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", db_url)
    monkeypatch.setenv("JOBAGENT_PREFERENCE_FILE", str(DEMO))


def other_file(tmp_path: Path) -> Path:
    path = tmp_path / "preference.yaml"
    path.write_text("locations: [Kaohsiung]\nremote_preference: remote\n")
    return path


def frontend_edit(db_url: str) -> None:
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE job_preference SET locations = '{Tainan}' WHERE id = 1")


def test_empty_database_is_initialized_from_yaml(settings):
    result = svc.init_preference(settings)

    assert result.status == "initialized"
    assert svc.get_preference(settings) == svc.load_preference_file(DEMO)


def test_existing_row_is_not_overwritten(settings, db_url, tmp_path):
    svc.init_preference(settings)
    frontend_edit(db_url)
    before = svc.get_preference(settings)

    result = svc.init_preference(settings)

    assert result.status == "kept"
    assert result.diff == ["locations: ['Tainan'] -> ['Taipei', 'New Taipei', 'Remote']"]
    assert svc.get_preference(settings) == before


def test_force_overwrites_and_reports_diff(settings, db_url):
    svc.init_preference(settings)
    frontend_edit(db_url)

    result = svc.init_preference(settings, force=True)

    assert result.status == "overwritten"
    assert result.diff == ["locations: ['Tainan'] -> ['Taipei', 'New Taipei', 'Remote']"]
    assert svc.get_preference(settings) == svc.load_preference_file(DEMO)


def test_matching_row_is_unchanged(settings):
    svc.init_preference(settings)

    assert svc.init_preference(settings).status == "unchanged"
    assert svc.init_preference(settings, force=True).status == "unchanged"


def test_round_trip_of_every_field(settings, tmp_path):
    path = tmp_path / "full.yaml"
    path.write_text(svc.to_yaml(svc.load_preference_file(DEMO)))

    svc.init_preference(settings, path=path)

    assert svc.get_preference(settings) == svc.load_preference_file(DEMO)


def test_empty_preference_round_trips(settings, tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text("remote_preference: any\n")

    svc.init_preference(settings, path=path)

    assert svc.get_preference(settings) == JobPreference()


def test_invalid_file_writes_nothing(settings, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("remote_preference: wfh\n")

    with pytest.raises(svc.PreferenceFileError):
        svc.init_preference(settings, path=bad)
    assert svc.get_preference(settings) is None


# --- CLI ---------------------------------------------------------------------------------------


def test_cli_init_then_show(cli_env):
    init = runner.invoke(app, ["preference", "init"])
    show = runner.invoke(app, ["preference", "show"])

    assert init.exit_code == 0, init.output
    assert init.stdout.strip() == f"Initialized job_preference from {DEMO}."
    assert show.exit_code == 0
    assert "remote_preference: hybrid" in show.stdout
    assert "- Backend Engineer" in show.stdout


def test_cli_init_keeps_database_and_shows_differences(cli_env, db_url, tmp_path):
    runner.invoke(app, ["preference", "init"])

    result = runner.invoke(app, ["preference", "init", "--file", str(other_file(tmp_path))])

    assert result.exit_code == 0
    assert "was not applied (the database wins)" in result.stdout
    assert "  remote_preference: 'hybrid' -> 'remote'" in result.stdout
    assert "Use --force" in result.stdout
    assert "Taipei" in runner.invoke(app, ["preference", "show"]).stdout


@pytest.fixture
def tty(monkeypatch):
    monkeypatch.setattr(cli_main, "_stdin_is_interactive", lambda: True)


def test_cli_force_asks_and_declining_changes_nothing(cli_env, tty, tmp_path):
    runner.invoke(app, ["preference", "init"])

    result = runner.invoke(
        app, ["preference", "init", "--force", "--file", str(other_file(tmp_path))], input="n\n"
    )

    assert result.exit_code == 1
    assert "would change the database:" in result.stdout
    assert "  locations: ['Taipei', 'New Taipei', 'Remote'] -> ['Kaohsiung']" in result.stdout
    assert "Nothing changed." in result.stdout
    assert "Taipei" in runner.invoke(app, ["preference", "show"]).stdout


@pytest.mark.parametrize(("flags", "stdin"), [(["--force"], "y\n"), (["--force", "--yes"], None)])
def test_cli_force_overwrites_after_showing_diff(cli_env, tty, tmp_path, flags, stdin):
    runner.invoke(app, ["preference", "init"])

    result = runner.invoke(
        app, ["preference", "init", *flags, "--file", str(other_file(tmp_path))], input=stdin
    )

    assert result.exit_code == 0, result.output
    assert "  remote_preference: 'hybrid' -> 'remote'" in result.stdout
    assert result.stdout.strip().endswith(
        "Overwrote job_preference with " + str(other_file(tmp_path)) + "."
    )
    assert "Kaohsiung" in runner.invoke(app, ["preference", "show"]).stdout


def test_cli_force_on_empty_database_initializes(cli_env):
    result = runner.invoke(app, ["preference", "init", "--force"])

    assert result.exit_code == 0
    assert result.stdout.strip() == f"Initialized job_preference from {DEMO}."


def test_cli_invalid_file_lists_every_problem(cli_env, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("remote_preference: wfh\nhard_filters: [salary]\nlocation: x\n")

    result = runner.invoke(app, ["preference", "init", "--file", str(bad)])

    assert result.exit_code == 1
    errors = [line for line in result.stderr.splitlines() if line.startswith("error:")]
    assert len(errors) == 3
    assert f"error: {bad}: unknown field 'location'" in errors
    assert result.stderr.strip().endswith("3 problem(s) in the preference file")


def test_cli_show_without_data(cli_env):
    result = runner.invoke(app, ["preference", "show"])

    assert result.exit_code == 1
    assert "No preferences in the database yet" in result.stdout


def test_cli_database_error_is_one_line(cli_env, monkeypatch, postgres_admin_url):
    unmigrated = create_database(postgres_admin_url)
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", unmigrated)

    result = runner.invoke(app, ["preference", "init"])

    assert result.exit_code == 1
    assert len(result.stderr.strip().splitlines()) == 1
    assert 'relation "job_preference" does not exist' in result.stderr


# --- QA round 1 ----------------------------------------------------------------------------------


def test_cli_force_without_terminal_requires_yes(cli_env, tmp_path):
    runner.invoke(app, ["preference", "init"])

    result = runner.invoke(
        app, ["preference", "init", "--force", "--file", str(other_file(tmp_path))], input=""
    )

    assert result.exit_code == 1
    assert "add --yes to overwrite" in result.stderr
    assert "Taipei" in runner.invoke(app, ["preference", "show"]).stdout


def test_cli_force_aborts_if_database_changed_after_diff(
    cli_env, tty, db_url, tmp_path, monkeypatch
):
    runner.invoke(app, ["preference", "init"])

    def confirm_while_frontend_edits(*args, **kwargs):
        frontend_edit(db_url)  # someone saves in the frontend while the prompt is open
        return True

    monkeypatch.setattr(cli_main.typer, "confirm", confirm_while_frontend_edits)
    result = runner.invoke(
        app, ["preference", "init", "--force", "--file", str(other_file(tmp_path))]
    )

    assert result.exit_code == 1
    assert "changed after the differences were shown" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert "Tainan" in runner.invoke(app, ["preference", "show"]).stdout


def test_service_rejects_stale_expected_row(settings, db_url):
    svc.init_preference(settings)
    seen = svc.preview_overwrite(settings).current
    frontend_edit(db_url)

    with pytest.raises(svc.PreferenceChangedError):
        svc.init_preference(settings, force=True, expected_current=seen)
    assert svc.get_preference(settings).locations == ["Tainan"]


@pytest.mark.parametrize("round_", range(6))
def test_concurrent_first_inits_do_not_overwrite_each_other(db_url, tmp_path, round_):
    import threading

    a = tmp_path / "a.yaml"
    a.write_text("locations: [Taipei]\n")
    b = tmp_path / "b.yaml"
    b.write_text("locations: [Kaohsiung]\n")
    settings = Settings(database_url=db_url)
    barrier = threading.Barrier(2)
    results: dict[str, svc.InitResult] = {}

    def run(name: str, path: Path) -> None:
        barrier.wait()
        results[name] = svc.init_preference(settings, path=path)

    threads = [threading.Thread(target=run, args=(n, p)) for n, p in (("a", a), ("b", b))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    statuses = sorted(r.status for r in results.values())
    assert statuses == ["initialized", "kept"]
    winner = next(n for n, r in results.items() if r.status == "initialized")
    stored = svc.get_preference(settings).locations
    assert stored == (["Taipei"] if winner == "a" else ["Kaohsiung"])
    loser = results["b" if winner == "a" else "a"]
    assert loser.diff and loser.diff[0].startswith("locations:")
