"""Helpers to run scripts/setup.sh against a pretend Docker (P9-7).

The real Docker is never started: ``docker`` on the PATH is a small script that answers the few
questions the setup asks and records every command it was given, so a test can read what would
have been run (and check that no secret was on a command line).
"""

import os
import pty
import select
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

FAKE_DOCKER = r"""#!/bin/bash
echo "docker $*" >> "$FAKE_DOCKER_LOG"
case "$1" in
  info)
    [ "${FAKE_DOCKER_DOWN:-0}" = 1 ] && exit 1
    case "$*" in *MemTotal*) echo "${FAKE_DOCKER_MEM:-17179869184}" ;; esac
    exit 0 ;;
  volume)
    [ -n "${FAKE_VOLUMES:-}" ] && echo "$FAKE_VOLUMES"; exit 0 ;;
  compose)
    shift
    case "$1" in
      version) [ "${FAKE_COMPOSE_MISSING:-0}" = 1 ] && exit 1; echo "${FAKE_COMPOSE_VERSION:-2.29.0}" ;;
      ps) [ "${FAKE_STACK_RUNNING:-0}" = 1 ] && echo "abc123" ; exit 0 ;;
      ls) [ -n "${FAKE_COMPOSE_LS:-}" ] && echo "$FAKE_COMPOSE_LS"; exit 0 ;;
      build|exec) exit 0 ;;
      --version) exit 0 ;;
      up) [ "${FAKE_FAIL_UP:-0}" = 1 ] && { echo "service embedder unhealthy" >&2; exit 1; }; exit 0 ;;
      run)
        case "$*" in
          *"gmail check"*) [ "${FAKE_TOKEN_OK:-0}" = 1 ] && exit 0 || exit 1 ;;
          *"gmail auth"*)
            if [ "${FAKE_AUTH_OK:-0}" = 1 ]; then echo '{"scopes": []}' > data/gmail_token.json; exit 0; fi
            exit 1 ;;
        esac
        exit 0 ;;
    esac ;;
esac
exit 0
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def project(tmp_path):
    """A throwaway copy of the files the setup needs, and a PATH with the pretend docker."""
    root = tmp_path / "repo"
    root.mkdir()
    shutil.copytree(
        REPO / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copy(REPO / ".env.example", root / ".env.example")
    shutil.copy(REPO / "docker-compose.yml", root / "docker-compose.yml")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    # the free disk space must not depend on the machine running the tests
    df = bin_dir / "df"
    df.write_text(
        '#!/bin/bash\necho "Filesystem 1024-blocks Used Available Capacity Mounted"\n'
        'echo "fake 1 1 ${FAKE_DF_KB:-900000000} 1% /"\n'
    )
    df.chmod(0o755)
    log = tmp_path / "docker.log"
    log.write_text("")
    return Project(root, bin_dir, log)


class Project:
    def __init__(self, root: Path, bin_dir: Path, log: Path) -> None:
        self.root, self.bin_dir, self.log = root, bin_dir, log
        self.system_path = "/usr/bin:/bin:/usr/sbin:/sbin"
        self.ports = {
            "POSTGRES_HOST_PORT": str(free_port()),
            "WEB_HOST_PORT": str(free_port()),
            "EMBEDDER_HOST_PORT": str(free_port()),
            "JOBAGENT_SETUP_AUTH_PORT": str(free_port()),
        }

    def without_any_docker(self) -> None:
        """A PATH with the usual tools but no `docker` at all (a CI runner has the real one)."""
        tools = self.bin_dir.parent / "tools"
        tools.mkdir()
        for folder in self.system_path.split(":"):
            for entry in Path(folder).glob("*"):
                if entry.name.startswith("docker") or (tools / entry.name).exists():
                    continue
                (tools / entry.name).symlink_to(entry)
        (self.bin_dir / "docker").unlink(missing_ok=True)
        self.system_path = str(tools)

    @property
    def env_file(self) -> Path:
        return self.root / ".env"

    def env(self, **extra: str) -> dict[str, str]:
        base = {
            "PATH": f"{self.bin_dir}:{self.system_path}",
            "HOME": str(self.root.parent),
            "FAKE_DOCKER_LOG": str(self.log),
            "TZ": "Asia/Taipei",
            # ports that are free on this machine (it may well run the real stack on the usual ones);
            # like docker compose, the setup lets the environment win over .env
            **self.ports,
        }
        base.update(extra)
        return base

    def run(self, *args: str, shell: str = "/bin/bash", **env: str) -> subprocess.CompletedProcess:
        """Run the setup without a terminal (so it never asks)."""
        return subprocess.run(
            [shell, "scripts/setup.sh", *args],
            cwd=self.root,
            env=self.env(**env),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
            check=False,
        )

    def docker_calls(self) -> list[str]:
        return [line for line in self.log.read_text().splitlines() if line]

    def read_env(self) -> dict[str, str]:
        values = {}
        for line in self.env_file.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                values[key] = value
        return values

    def run_on_terminal(
        self, script: list[tuple[str, str]], *, shell: str = "/bin/bash", **env: str
    ):
        """Run on a real pseudo-terminal: for each (text to wait for, text to send) pair, wait for
        the text in the output and send the answer. A send of "\\x03" is Ctrl-C. Returns
        (exit code, everything the terminal showed)."""
        pid, fd = pty.fork()
        if pid == 0:  # child
            os.chdir(self.root)
            os.execve(shell, [shell, "scripts/setup.sh"], self.env(**env))
        shown = b""
        deadline = time.time() + 90
        pending = list(script)
        status = None
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if ready:
                try:
                    data = os.read(fd, 4096)
                except OSError:
                    data = b""
                if not data:
                    break
                shown += data
            if pending and pending[0][0].encode() in shown:
                _, answer = pending.pop(0)
                shown += b""  # keep what was seen; the wait text stays in the buffer
                if answer == "\x03":
                    # the prompt is printed just before `read` starts: a signal in between can
                    # leave bash waiting; nobody presses Ctrl-C that fast
                    time.sleep(0.3)
                os.write(fd, answer.encode())
                # forget the matched text so the next wait looks at what comes after it
                shown = shown.replace(
                    script[len(script) - len(pending) - 1][0].encode(), b"<seen>", 1
                )
            finished, code = os.waitpid(pid, os.WNOHANG)
            if finished:
                status = code
                break
        else:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            raise AssertionError(
                f"the setup did not finish; it showed:\n{shown.decode(errors='replace')}"
            )
        if status is None:
            _, status = os.waitpid(pid, 0)
        try:  # collect what was printed just before it ended
            while select.select([fd], [], [], 0.1)[0]:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                shown += chunk
        except OSError:
            pass
        return os.waitstatus_to_exitcode(status), shown.decode(errors="replace")


@pytest.fixture
def busy_port():
    """A port something is listening on, for the duration of the test."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    yield server.getsockname()[1]
    server.close()
