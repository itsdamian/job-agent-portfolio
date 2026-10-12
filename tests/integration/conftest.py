"""Testcontainers fixtures: one pgvector container per session, a fresh database per test."""

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import make_url

# Same image as docker-compose.yml (Task 4); keep the tag and digest in sync.
PGVECTOR_IMAGE = (
    "pgvector/pgvector:0.8.7-pg17-bookworm"
    "@sha256:ac08538c6f8b9904c33c8224c5e5706dbe760aca29db1d096972b4052c22a75d"
)


def _docker_unavailable_reason() -> str | None:
    try:
        import docker

        docker.from_env().ping()
    except Exception as exc:  # any failure means containers cannot be started
        return f"Docker not available for Testcontainers tests: {exc}"
    return None


def _running_in_ci() -> bool:
    """GitHub Actions (and scripts/ci.sh) set CI=true."""
    return os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}


def require_docker() -> None:
    """Skip locally without Docker, but fail in CI so integration tests never silently vanish."""
    reason = _docker_unavailable_reason()
    if reason is None:
        return
    if _running_in_ci():
        pytest.fail(f"{reason} (CI=true: integration tests must run)", pytrace=False)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def postgres_admin_url() -> Iterator[str]:
    """Plain postgresql:// URL of the container's superuser and default database."""
    require_docker()

    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(PGVECTOR_IMAGE, driver=None) as container:
        yield container.get_connection_url()


def create_database(admin_url: str) -> str:
    """Create an empty database and return its URL (same credentials as admin_url)."""
    name = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    return make_url(admin_url).set(database=name).render_as_string(hide_password=False)


@pytest.fixture
def empty_db_url(postgres_admin_url: str) -> str:
    return create_database(postgres_admin_url)


@pytest.fixture(scope="session")
def migrated_db_url(postgres_admin_url: str) -> str:
    """A database at head, shared by tests that roll back their own changes."""
    from jobagent.services import database

    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url
