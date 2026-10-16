"""Asking whether an import runs must never take the import's lock (Task 27b)."""

import threading

import psycopg
import pytest
from sqlalchemy import text

from jobagent.services import status
from jobagent.storage.db import make_engine
from jobagent.storage.repos import ingest as repo
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration


@pytest.fixture
def db_url(postgres_admin_url: str) -> str:
    return create_database(postgres_admin_url)


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    engine.dispose()


def raw(url: str) -> psycopg.Connection:
    return psycopg.connect(url.replace("+psycopg", ""), autocommit=True)


def test_no_import_means_not_running(engine):
    assert status.import_is_running(engine) is False


def test_a_lock_held_by_another_session_is_reported_and_released_again(db_url, engine):
    holder = raw(db_url)
    try:
        holder.execute("SELECT pg_advisory_lock(hashtext('jobagent.ingest'))")

        assert status.import_is_running(engine) is True
        assert status.import_is_running(engine) is True  # asking changes nothing
    finally:
        holder.close()

    assert status.import_is_running(engine) is False


def test_asking_leaves_the_lock_free_for_an_import_that_starts_right_after(db_url, engine):
    assert status.import_is_running(engine) is False

    with make_engine(db_url).connect().execution_options(isolation_level="AUTOCOMMIT") as other:
        assert repo.try_lock(other) is True
        assert status.import_is_running(engine) is True
        repo.unlock(other)


def test_the_status_check_never_makes_a_concurrent_lock_attempt_fail(db_url, engine):
    # the old implementation took the lock to look: a starting import could lose to the check
    stop = threading.Event()
    errors: list[BaseException] = []

    def poll() -> None:
        try:
            while not stop.is_set():
                status.import_is_running(engine)
        except BaseException as exc:  # noqa: BLE001 - reported by the test
            errors.append(exc)

    thread = threading.Thread(target=poll)
    thread.start()
    failures = 0
    try:
        with raw(db_url) as conn:
            for _ in range(300):
                got = conn.execute(
                    "SELECT pg_try_advisory_lock(hashtext('jobagent.ingest'))"
                ).fetchone()[0]
                if got:
                    conn.execute("SELECT pg_advisory_unlock(hashtext('jobagent.ingest'))")
                else:
                    failures += 1
    finally:
        stop.set()
        thread.join(10)

    assert errors == [] and failures == 0


def test_the_status_check_takes_no_lock_at_all(db_url, engine):
    status.import_is_running(engine)

    with raw(db_url) as conn:
        held = conn.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'").fetchone()
    assert held[0] == 0


def test_another_advisory_lock_is_not_the_import(db_url, engine):
    holder = raw(db_url)
    try:
        holder.execute("SELECT pg_advisory_lock(hashtext('something.else'))")
        holder.execute("SELECT pg_advisory_lock(7)")
        holder.execute("SELECT pg_advisory_lock(1, 2)")

        assert status.import_is_running(engine) is False
    finally:
        holder.close()


def test_the_two_argument_form_with_the_same_halves_is_not_the_import(db_url, engine):
    # pg_advisory_lock(classid, objid) shares the numbers but has objsubid 2
    with engine.connect() as conn:
        key = conn.execute(text("SELECT hashtext('jobagent.ingest')::bigint")).scalar_one()
    high, low = (key >> 32) & 0xFFFFFFFF, key & 0xFFFFFFFF
    to_int4 = lambda v: v - (1 << 32) if v >= (1 << 31) else v  # noqa: E731
    holder = raw(db_url)
    try:
        holder.execute("SELECT pg_advisory_lock(%s, %s)", (to_int4(high), to_int4(low)))

        assert status.import_is_running(engine) is False
    finally:
        holder.close()


@pytest.mark.parametrize("name", [f"probe.{i}" for i in range(40)])
def test_keys_of_both_signs_are_matched_exactly(db_url, engine, name):
    holder = raw(db_url)
    try:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (name,))
        with engine.connect() as conn:
            assert repo.is_locked(conn, name) is True
            assert repo.is_locked(conn, name + ".other") is False
    finally:
        holder.close()
    with engine.connect() as conn:
        assert repo.is_locked(conn, name) is False


def test_the_probe_names_cover_negative_and_positive_hashes(engine):
    with engine.connect() as conn:
        signs = {
            conn.execute(text("SELECT hashtext(:n) < 0"), {"n": f"probe.{i}"}).scalar_one()
            for i in range(40)
        }

    assert signs == {True, False}


def test_a_lock_in_another_database_does_not_count(postgres_admin_url, db_url, engine):
    other_url = create_database(postgres_admin_url)
    holder = raw(other_url)
    try:
        holder.execute("SELECT pg_advisory_lock(hashtext('jobagent.ingest'))")

        assert status.import_is_running(engine) is False
    finally:
        holder.close()


def test_the_real_import_lock_and_the_status_agree(db_url, engine):
    with make_engine(db_url).connect().execution_options(isolation_level="AUTOCOMMIT") as one:
        assert status.import_is_running(engine) is False
        assert repo.try_lock(one) is True
        assert status.import_is_running(engine) is True
        with make_engine(db_url).connect().execution_options(isolation_level="AUTOCOMMIT") as two:
            assert repo.try_lock(two) is False  # a second import is still refused
        repo.unlock(one)
    assert status.import_is_running(engine) is False
