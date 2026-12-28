"""scripts/setup.sh: fresh run, re-run, missing Docker, busy ports, Ctrl-C, Gmail (P9-7).

Run under macOS's own bash 3.2 where there is one, and under whatever `bash` is on the PATH.
"""

import hashlib
import os
import re
import shutil
import time
from pathlib import Path

import pytest

SHELLS = sorted({s for s in ("/bin/bash", shutil.which("bash")) if s})
SECRET = "sk-ant-test-0123456789abcdef"
MANAGED = (
    "POSTGRES_PASSWORD", "JOBAGENT_API_TOKEN", "JOBAGENT_DATABASE_URL", "JOBAGENT_TIMEZONE",
    "JOBAGENT_INGEST_TIME", "JOBAGENT_GMAIL_LABEL", "JOBAGENT_GMAIL_SENDER_DOMAINS",
)  # fmt: skip


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def leftovers(project) -> list[str]:
    return sorted(p.name for p in project.root.iterdir() if p.name.startswith(".env.setup"))


@pytest.fixture(params=SHELLS)
def shell(request):
    return request.param


# ---- a fresh run -------------------------------------------------------------------------------


def test_a_fresh_non_interactive_run_asks_nothing_and_finishes(project, shell):
    out = project.run("--yes", shell=shell, JOBAGENT_SETUP_ANTHROPIC_API_KEY=SECRET)

    assert out.returncode == 0, out.stderr
    assert (
        "Done." in out.stdout and f"http://127.0.0.1:{project.ports['WEB_HOST_PORT']}" in out.stdout
    )
    env = project.read_env()
    assert re.fullmatch(r"[0-9a-f]{48}", env["POSTGRES_PASSWORD"])
    assert re.fullmatch(r"[0-9a-f]{48}", env["JOBAGENT_API_TOKEN"])
    assert (
        env["POSTGRES_PASSWORD"] in env["JOBAGENT_DATABASE_URL"]
        and "change-me" not in project.env_file.read_text()
    )
    assert env["ANTHROPIC_API_KEY"] == SECRET
    assert env["JOBAGENT_TIMEZONE"] == "Asia/Taipei" and env["JOBAGENT_INGEST_TIME"] == "06:30"
    assert env["JOBAGENT_GMAIL_LABEL"] == "job-alerts"
    assert env["JOBAGENT_GMAIL_SENDER_DOMAINS"] == "linkedin.com,indeed.com"
    calls = project.docker_calls()
    assert any(c.startswith("docker compose up -d --build --wait") for c in calls)
    assert any("config check" in c for c in calls)


def test_the_env_file_is_private_and_nothing_secret_is_printed_or_passed_to_docker(project, shell):
    out = project.run("--yes", shell=shell, JOBAGENT_SETUP_ANTHROPIC_API_KEY=SECRET)

    assert oct(project.env_file.stat().st_mode & 0o777) == "0o600"
    env = project.read_env()
    for secret in (SECRET, env["POSTGRES_PASSWORD"], env["JOBAGENT_API_TOKEN"]):
        assert secret not in out.stdout + out.stderr
        assert secret not in project.log.read_text()
    assert leftovers(project) == []  # no temporary files


def test_the_answers_in_the_environment_are_used(project):
    out = project.run(
        "--yes",
        JOBAGENT_SETUP_TIMEZONE="Europe/Berlin", JOBAGENT_SETUP_INGEST_TIME="07:15",
        JOBAGENT_SETUP_GMAIL_LABEL="alerts_2", JOBAGENT_SETUP_GMAIL_SENDER_DOMAINS="a.com,b.org",
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    env = project.read_env()
    assert (env["JOBAGENT_TIMEZONE"], env["JOBAGENT_INGEST_TIME"]) == ("Europe/Berlin", "07:15")
    assert (env["JOBAGENT_GMAIL_LABEL"], env["JOBAGENT_GMAIL_SENDER_DOMAINS"]) == (
        "alerts_2",
        "a.com,b.org",
    )


def test_without_a_key_the_run_still_finishes_and_says_what_stays_off(project):
    out = project.run("--yes")
    assert out.returncode == 0
    assert project.read_env().get("ANTHROPIC_API_KEY", "") == ""
    assert "no Anthropic key" in out.stderr


@pytest.mark.parametrize("key", ["sk-ant-a&b\\c/d$e\"f'g|h;i", "sk-ant- with space"])
def test_a_key_with_awkward_characters_is_stored_exactly(project, key):
    assert project.run("--yes", JOBAGENT_SETUP_ANTHROPIC_API_KEY=key).returncode == 0
    assert project.read_env()["ANTHROPIC_API_KEY"] == key


def test_invalid_answers_stop_before_anything_is_written(project):
    out = project.run("--yes", JOBAGENT_SETUP_INGEST_TIME="25:99")
    assert out.returncode == 1 and "not valid for INGEST_TIME" in out.stderr
    assert not project.env_file.exists() and leftovers(project) == []
    out = project.run("--yes", JOBAGENT_SETUP_GMAIL_LABEL="bad label!")
    assert out.returncode == 1 and not project.env_file.exists()


# ---- running it again --------------------------------------------------------------------------


def test_a_second_run_changes_nothing(project, shell):
    project.run("--yes", shell=shell, JOBAGENT_SETUP_ANTHROPIC_API_KEY=SECRET)
    before, stamp = digest(project.env_file), project.env_file.stat().st_mtime_ns
    time.sleep(0.05)

    again = project.run("--yes", shell=shell)

    assert again.returncode == 0 and "nothing changed" in again.stdout
    assert digest(project.env_file) == before
    assert project.env_file.stat().st_mtime_ns == stamp  # not even rewritten


def test_what_the_person_set_is_never_overwritten_and_only_gaps_are_filled(project):
    project.run("--yes", JOBAGENT_SETUP_ANTHROPIC_API_KEY=SECRET)
    text = project.env_file.read_text()
    text = text.replace("WEB_HOST_PORT=8080", "WEB_HOST_PORT=8099")
    text = re.sub(r"^JOBAGENT_API_TOKEN=.*$", "JOBAGENT_API_TOKEN=", text, flags=re.M)  # a gap
    text = re.sub(r"^JOBAGENT_TIMEZONE=.*$", "JOBAGENT_TIMEZONE=Europe/Paris", text, flags=re.M)
    project.env_file.write_text(text)
    old = project.read_env()

    again = project.run(
        "--yes",
        WEB_HOST_PORT="",  # let the .env value count, as it would for a person
        JOBAGENT_SETUP_TIMEZONE="Asia/Tokyo",
        JOBAGENT_SETUP_ANTHROPIC_API_KEY="sk-ant-other",
    )

    assert again.returncode == 0, again.stderr
    new = project.read_env()
    assert new["WEB_HOST_PORT"] == "8099"  # edited by hand: kept
    assert new["JOBAGENT_TIMEZONE"] == "Europe/Paris"  # set: the new answer is ignored
    assert new["ANTHROPIC_API_KEY"] == SECRET  # set: kept
    assert new["POSTGRES_PASSWORD"] == old["POSTGRES_PASSWORD"]
    assert re.fullmatch(r"[0-9a-f]{48}", new["JOBAGENT_API_TOKEN"])  # the gap was filled
    assert "http://127.0.0.1:8099" in again.stdout


def test_data_is_never_touched(project):
    data = project.root / "data"
    data.mkdir()
    (data / "keep.txt").write_text("my notes")
    (data / "gmail_token.json").write_text('{"scopes": ["x"]}')
    before = {p.name: digest(p) for p in data.iterdir()}

    project.run("--yes", FAKE_TOKEN_OK="1")
    project.run("--yes", FAKE_TOKEN_OK="1")

    assert {p.name: digest(p) for p in data.iterdir()} == before


# ---- what is missing or in the way -------------------------------------------------------------


def test_without_docker_it_says_how_to_install_it_and_writes_nothing(project, shell):
    project.without_any_docker()
    out = project.run("--yes", shell=shell)
    assert out.returncode == 1
    assert "Docker is not installed" in out.stderr and "docs.docker.com" in out.stderr
    assert not project.env_file.exists() and leftovers(project) == []


def test_docker_that_is_not_running_is_a_clear_error(project):
    out = project.run("--yes", FAKE_DOCKER_DOWN="1")
    assert out.returncode == 1 and "not running" in out.stderr and "Docker Desktop" in out.stderr


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"FAKE_COMPOSE_MISSING": "1"}, "Compose v2 is missing"),
        ({"FAKE_COMPOSE_VERSION": "1.29.2"}, "too old"),
    ],
)
def test_compose_v2_is_required(project, env, message):
    out = project.run("--yes", **env)
    assert out.returncode == 1 and message in out.stderr


def test_too_little_docker_memory_stops_with_what_to_do_and_can_be_overridden(project):
    out = project.run("--yes", FAKE_DOCKER_MEM=str(2 * 1024**3))
    assert out.returncode == 1 and "about 2.0 GiB" in out.stderr and "at least 6 GiB" in out.stderr
    assert not project.env_file.exists()
    assert (
        project.run(
            "--yes", FAKE_DOCKER_MEM=str(2 * 1024**3), JOBAGENT_SETUP_SKIP_RESOURCE_CHECK="1"
        ).returncode
        == 0
    )


def test_a_busy_port_stops_the_run_and_names_the_setting_to_change(project, busy_port, shell):
    out = project.run("--yes", shell=shell, WEB_HOST_PORT=str(busy_port))

    assert out.returncode == 1
    assert f"WEB_HOST_PORT={busy_port}" in out.stderr
    assert "set a different number in .env" in out.stderr
    assert not any(c.startswith("docker compose up") for c in project.docker_calls())
    assert project.env_file.exists() and "change-me" not in project.env_file.read_text()  # whole

    # a port written in .env counts too (an environment variable would win, so clear it)
    project.env_file.write_text(project.env_file.read_text() + f"EMBEDDER_HOST_PORT={busy_port}\n")
    again = project.run("--yes", shell=shell, EMBEDDER_HOST_PORT="")
    assert again.returncode == 1 and f"EMBEDDER_HOST_PORT={busy_port}" in again.stderr


def test_ports_held_by_this_projects_own_containers_are_fine(project, busy_port):
    out = project.run("--yes", WEB_HOST_PORT=str(busy_port), FAKE_STACK_RUNNING="1")
    assert out.returncode == 0 and "already running" in out.stdout


def test_a_stack_that_does_not_become_healthy_says_which_command_to_look_at(project):
    out = project.run("--yes", FAKE_FAIL_UP="1")
    assert out.returncode == 1
    assert (
        "did not all become healthy" in out.stderr and "docker compose logs --tail 50" in out.stderr
    )
    assert project.env_file.exists()  # the setup done so far is kept


def test_options_and_help(project):
    helped = project.run("--help")
    assert helped.returncode == 0 and "One-command setup" in helped.stdout
    assert "JOBAGENT_SETUP_ANTHROPIC_API_KEY" in helped.stdout
    bad = project.run("--frobnicate")
    assert bad.returncode == 1 and "unknown option" in bad.stderr
    stopped = project.run("--yes", "--no-start")
    assert stopped.returncode == 0 and not any("compose up" in c for c in project.docker_calls())


# ---- embedding mode ----------------------------------------------------------------------------


def test_light_mode_writes_the_model_its_prefixes_and_a_lower_memory_cap(project, shell):
    out = project.run("--yes", shell=shell, JOBAGENT_SETUP_EMBEDDING_MODE="light")
    assert out.returncode == 0, out.stderr
    env = project.read_env()
    assert env["JOBAGENT_EMBEDDER_MODEL"] == "intfloat/multilingual-e5-small"
    assert env["JOBAGENT_EMBEDDER_MODEL_REVISION"] == "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    assert env["JOBAGENT_EMBEDDER_QUERY_PREFIX"] == '"query: "'
    assert env["JOBAGENT_EMBEDDER_PASSAGE_PREFIX"] == '"passage: "'
    assert env["JOBAGENT_EMBEDDER_MEM_LIMIT"] == "1536m"


def test_full_mode_is_the_default_and_an_existing_env_keeps_its_model(project):
    project.run("--yes")
    env = project.read_env()
    assert "JOBAGENT_EMBEDDER_MODEL" not in env and env["JOBAGENT_EMBEDDER_MEM_LIMIT"] == "4g"

    before = digest(project.env_file)
    assert project.run("--yes").returncode == 0
    assert digest(project.env_file) == before


def test_changing_the_mode_of_an_existing_env_says_to_rebuild_and_can_go_back(project):
    project.run("--yes")
    out = project.run("--yes", JOBAGENT_SETUP_EMBEDDING_MODE="light")
    assert "embeddings rebuild --confirm" in out.stderr

    out = project.run("--yes", JOBAGENT_SETUP_EMBEDDING_MODE="full")
    env = project.read_env()
    assert env["JOBAGENT_EMBEDDER_MODEL"] == "BAAI/bge-m3"
    assert env["JOBAGENT_EMBEDDER_MEM_LIMIT"] == "4g"
    assert env["JOBAGENT_EMBEDDER_QUERY_PREFIX"] == ""


def test_an_unknown_mode_stops_before_anything_is_written(project):
    out = project.run("--yes", JOBAGENT_SETUP_EMBEDDING_MODE="tiny")
    assert out.returncode == 1 and "full or light" in out.stderr
    assert not project.env_file.exists()


def test_light_mode_passes_on_a_machine_too_small_for_the_full_model(project):
    small = str(3 * 1024**3)
    full = project.run("--yes", FAKE_DOCKER_MEM=small)
    assert full.returncode == 1 and "JOBAGENT_SETUP_EMBEDDING_MODE=light" in full.stderr
    light = project.run("--yes", FAKE_DOCKER_MEM=small, JOBAGENT_SETUP_EMBEDDING_MODE="light")
    assert light.returncode == 0, light.stderr


# ---- on a terminal -----------------------------------------------------------------------------


def test_asks_with_defaults_hides_the_key_and_writes_the_answers(project, shell):
    code, shown = project.run_on_terminal(
        [
            ("Time zone for the daily import", "Europe/Berlin\n"),
            ("Time of day for the import", "\n"),  # Enter: the default
            ("Gmail label that holds", "my-alerts\n"),
            ("Sender domains to read", "\n"),
            ("Anthropic API key", SECRET + "\n"),
            ("Embedding model", "\n"),  # Enter: full
            ("Press Enter when data/client_secret.json", "s\n"),  # skip Gmail
        ],
        shell=shell,
        JOBAGENT_SETUP_SKIP_GMAIL="0",
    )
    assert code == 0, shown
    env = project.read_env()
    assert env["JOBAGENT_TIMEZONE"] == "Europe/Berlin" and env["JOBAGENT_INGEST_TIME"] == "06:30"
    assert env["JOBAGENT_GMAIL_LABEL"] == "my-alerts" and env["ANTHROPIC_API_KEY"] == SECRET
    assert SECRET not in shown  # typing was not echoed, and the script never prints it
    assert "[06:30]" in shown and "(hidden, Enter to skip)" in shown


def test_ctrl_c_at_a_prompt_leaves_no_env_file_and_no_temporary_files(project, shell):
    code, shown = project.run_on_terminal([("Time zone for the daily import", "\x03")], shell=shell)
    assert code == 130, shown
    assert "No changes were made" in shown
    assert not project.env_file.exists() and leftovers(project) == []


def test_ctrl_c_during_a_rerun_keeps_the_old_env_file_whole(project):
    project.run("--yes")
    text = project.env_file.read_text()
    project.env_file.write_text(re.sub(r"^JOBAGENT_TIMEZONE=.*\n", "", text, flags=re.M))
    before = digest(project.env_file)

    code, _ = project.run_on_terminal([("Time zone for the daily import", "\x03")])

    assert code == 130
    assert digest(project.env_file) == before and leftovers(project) == []


# ---- Gmail -------------------------------------------------------------------------------------


def test_an_existing_read_only_token_is_verified_and_kept(project):
    data = project.root / "data"
    data.mkdir()
    (data / "gmail_token.json").write_text("{}")
    out = project.run("--yes", FAKE_TOKEN_OK="1")
    assert out.returncode == 0 and "can only read mail" in out.stdout
    assert any("gmail check" in c for c in project.docker_calls())


def test_a_token_that_is_not_read_only_stops_the_run_and_is_left_alone(project):
    data = project.root / "data"
    data.mkdir()
    (data / "gmail_token.json").write_text("{}")
    out = project.run("--yes", FAKE_TOKEN_OK="0")
    assert out.returncode == 1 and "Could not confirm" in out.stderr
    assert (data / "gmail_token.json").read_text() == "{}"


def test_without_a_client_file_the_steps_to_get_one_are_shown_and_the_run_goes_on(project):
    out = project.run("--yes")
    assert out.returncode == 0
    assert (
        "Create credentials > OAuth client ID" in out.stdout
        and "data/client_secret.json" in out.stdout
    )
    assert "Gmail is skipped" in out.stderr


def test_the_sign_in_uses_a_fixed_published_port_and_checks_the_token(project):
    (project.root / "data").mkdir()
    (project.root / "data" / "client_secret.json").write_text("{}")
    code, shown = project.run_on_terminal(
        [
            ("Time zone for the daily import", "\n"),
            ("Time of day for the import", "\n"),
            ("Gmail label that holds", "\n"),
            ("Sender domains to read", "\n"),
            ("Anthropic API key", "\n"),
            ("Embedding model", "\n"),
        ],
        FAKE_AUTH_OK="1",
        FAKE_TOKEN_OK="1",
    )
    assert code == 0, shown
    assert any("gmail auth" in c for c in project.docker_calls()), shown
    auth = next(c for c in project.docker_calls() if "gmail auth" in c)
    port = project.ports["JOBAGENT_SETUP_AUTH_PORT"]
    assert (
        f"-p 127.0.0.1:{port}:{port}" in auth
        and f"--host 0.0.0.0 --port {port} --no-browser" in auth
    )
    assert "JOBAGENT_GMAIL_CLIENT_SECRET_FILE=/app/data/client_secret.json" in auth
    assert "Gmail authorised, read-only" in shown
    assert os.path.exists(project.root / "data" / "gmail_token.json")


def test_when_the_sign_in_fails_the_fallback_steps_work(project):
    (project.root / "data").mkdir()
    (project.root / "data" / "client_secret.json").write_text("{}")
    answers = [
        ("Time zone for the daily import", "\n"), ("Time of day for the import", "\n"),
        ("Gmail label that holds", "\n"), ("Sender domains to read", "\n"),
        ("Anthropic API key", "\n"), ("Embedding model", "\n"),
    ]  # fmt: skip
    code, shown = project.run_on_terminal(answers, FAKE_AUTH_OK="0")
    assert code == 0, shown  # the app still starts without Gmail
    assert "the sign-in did not finish" in shown
    assert (
        "uv run jobagent gmail auth" in shown
        and "copy the resulting gmail_token.json" in shown.replace("\r\n", " ")
    )

    # Fallback B or C: the token appears in data/ (made on the host), and a re-run accepts it
    (project.root / "data" / "gmail_token.json").write_text('{"scopes": ["gmail.readonly"]}')
    out = project.run("--yes", FAKE_TOKEN_OK="1")
    assert out.returncode == 0 and "can only read mail" in out.stdout


def test_a_busy_sign_in_port_falls_back_instead_of_hanging(project, busy_port):
    (project.root / "data").mkdir()
    (project.root / "data" / "client_secret.json").write_text("{}")
    answers = [
        ("Time zone for the daily import", "\n"), ("Time of day for the import", "\n"),
        ("Gmail label that holds", "\n"), ("Sender domains to read", "\n"),
        ("Anthropic API key", "\n"), ("Embedding model", "\n"),
    ]  # fmt: skip
    code, shown = project.run_on_terminal(answers, JOBAGENT_SETUP_AUTH_PORT=str(busy_port))
    assert code == 0 and f"port {busy_port} is busy" in shown
    assert not any("gmail auth" in c for c in project.docker_calls())


# ---- another copy of this project already runs -----------------------------------------------


def listing(path: str) -> str:
    return f'[{{"Name":"jobagent","Status":"running(6)","ConfigFiles":"{path}"}}]'


def test_a_running_copy_in_another_folder_is_never_taken_over(project, shell):
    other = listing("/somewhere/else/job-agent/docker-compose.yml")
    out = project.run("--yes", shell=shell, FAKE_COMPOSE_LS=other)
    assert out.returncode == 1
    assert "belongs to another folder: /somewhere/else/job-agent" in out.stderr
    assert "COMPOSE_PROJECT_NAME=jobagent2" in out.stderr
    assert not project.env_file.exists() and leftovers(project) == []
    assert not any(
        c.startswith("docker compose up") or "build" in c for c in project.docker_calls()
    )


def test_this_folders_own_running_project_is_fine(project):
    mine = listing(f"{project.root.resolve()}/docker-compose.yml")
    out = project.run("--yes", FAKE_COMPOSE_LS=mine)
    assert out.returncode == 0, out.stderr


def entry(name: str, path: str) -> str:
    return f'{{"Name":"{name}","Status":"running(6)","ConfigFiles":"{path}"}}'


def test_only_the_project_with_exactly_our_name_counts(project):
    # a jobagent2 elsewhere must not be mistaken for ours (the listing is substring-matched)
    mine = f"{project.root.resolve()}/docker-compose.yml"
    both = (
        "[" + entry("jobagent", mine) + "," + entry("jobagent2", "/else/b/docker-compose.yml") + "]"
    )
    assert project.run("--yes", FAKE_COMPOSE_LS=both).returncode == 0
    reverse = (
        "[" + entry("jobagent2", "/else/b/docker-compose.yml") + "," + entry("jobagent", mine) + "]"
    )
    assert project.run("--yes", FAKE_COMPOSE_LS=reverse).returncode == 0


def test_a_project_name_in_env_is_what_the_clash_check_uses(project):
    mine = f"{project.root.resolve()}/docker-compose.yml"
    both = (
        "[" + entry("jobagent", "/else/a/docker-compose.yml") + "," + entry("jobagent2", mine) + "]"
    )
    project.env_file.write_text("COMPOSE_PROJECT_NAME=jobagent2\n")
    out = project.run("--yes", FAKE_COMPOSE_LS=both)
    assert out.returncode == 0, out.stderr
    # and the same listing is refused for the pinned name
    project.env_file.unlink()
    refused = project.run("--yes", FAKE_COMPOSE_LS=both)
    assert refused.returncode == 1 and "/else/a" in refused.stderr
    assert "COMPOSE_PROJECT_NAME=jobagent2" in refused.stderr


def test_a_failing_listing_does_not_block_the_setup(project):
    assert project.run("--yes", FAKE_COMPOSE_LS="not json at all").returncode == 0


def test_an_old_database_volume_with_no_password_in_env_stops_the_run(project):
    out = project.run("--yes", FAKE_VOLUMES="jobagent_pgdata")
    assert out.returncode == 1
    assert "jobagent_pgdata" in out.stderr and "POSTGRES_PASSWORD" in out.stderr
    assert not project.env_file.exists()


def test_an_existing_password_makes_the_old_volume_fine(project):
    project.env_file.write_text("POSTGRES_PASSWORD=already-set\n")
    assert project.run("--yes", FAKE_VOLUMES="jobagent_pgdata").returncode == 0
    assert "POSTGRES_PASSWORD=already-set" in project.env_file.read_text()


def test_a_client_file_from_elsewhere_is_copied_into_the_data_folder(project, tmp_path):
    src = tmp_path / "client_secret_999.json"
    src.write_text('{"installed": {}}')
    out = project.run("--yes", JOBAGENT_SETUP_GMAIL_CLIENT_SECRET=str(src), FAKE_AUTH_OK="1")
    assert out.returncode == 0, out.stderr
    copied = project.root / "data" / "client_secret.json"
    assert copied.read_text() == '{"installed": {}}' and (copied.stat().st_mode & 0o777) == 0o600
    assert src.read_text() == '{"installed": {}}'


def test_a_token_check_that_fails_shows_why_and_does_not_say_delete_unconditionally(project):
    (project.root / "data").mkdir()
    (project.root / "data" / "gmail_token.json").write_text("{}")
    out = project.run("--yes", FAKE_TOKEN_OK="0")
    assert out.returncode == 1
    assert "Could not confirm" in out.stderr and "otherwise fix what it names" in out.stderr
    assert (project.root / "data" / "gmail_token.json").read_text() == "{}"


def reported(setting_gib: float) -> str:
    return str(int(setting_gib * 0.97 * 1024**3))  # Docker reports about 97% of the setting


def test_the_memory_limits_follow_what_docker_desktop_reports(project):
    assert project.run("--yes", FAKE_DOCKER_MEM=reported(4)).returncode == 1
    five = project.run("--yes", FAKE_DOCKER_MEM=reported(5))
    assert five.returncode == 0 and "6 GiB or more is comfortable" in five.stdout + five.stderr
    project.env_file.unlink()
    six = project.run("--yes", FAKE_DOCKER_MEM=reported(6))
    assert six.returncode == 0 and "comfortable" not in six.stdout + six.stderr


def test_a_client_file_with_another_name_inside_the_data_folder_is_still_used(project):
    (project.root / "data").mkdir()
    odd = project.root / "data" / "creds.json"
    odd.write_text("{}")
    out = project.run("--yes", JOBAGENT_SETUP_GMAIL_CLIENT_SECRET=str(odd), FAKE_AUTH_OK="1")
    assert out.returncode == 0, out.stderr
    assert (project.root / "data" / "client_secret.json").exists()
    assert odd.exists()


def test_a_tiny_memory_reading_prints_a_leading_zero(project):
    out = project.run("--yes", FAKE_DOCKER_MEM=str(800 * 1024**2))
    assert "about 0.7 GiB" in out.stderr or "about 0.8 GiB" in out.stderr


def test_too_little_free_disk_stops_before_anything_is_written(project):
    out = project.run("--yes", FAKE_DF_KB=str(3 * 1024 * 1024))
    assert out.returncode == 1 and "Only about 3 GiB of disk is free" in out.stderr
    assert not project.env_file.exists()
