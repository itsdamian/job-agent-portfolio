from pathlib import Path

import pytest
from sqlalchemy import text

from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database, demo
from jobagent.services import experience as experience_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import ingest as ingest_repo
from tests.integration.conftest import create_database


@pytest.fixture
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)  # its own: the loader commits
    database.upgrade(url=url)
    return url


@pytest.fixture
def engine(db_url, monkeypatch):
    fake = FakeEmbedder()
    monkeypatch.setattr(demo, "embedder_from_settings", lambda _: fake)
    engine = make_engine(db_url)
    yield engine
    engine.dispose()


def load(db_url, engine, **kwargs):
    # a key is set on purpose: loading samples must not call the model even then
    llm = LLMSettings(anthropic_api_key="sk-test-not-used")
    return demo.load_demo_postings(Settings(database_url=db_url), llm, engine=engine, **kwargs)


def import_experience(db_url):
    experience_service.import_experience(
        Path("seed/demo/experience.yaml"), Settings(database_url=db_url), embedder=FakeEmbedder()
    )


def count(engine, sql):
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def test_samples_are_stored_and_screened_without_a_model(db_url, engine):
    import_experience(db_url)

    result = load(db_url, engine)

    expected = len(demo.read_jobs(demo.DEFAULT_FILE))
    assert result.loaded == expected
    assert count(engine, "SELECT count(*) FROM job_posting WHERE source = 'demo'") == expected
    assert count(engine, "SELECT count(*) FROM job_screening") == expected
    assert count(engine, "SELECT count(*) FROM llm_call") == 0
    assert (
        count(engine, "SELECT count(*) FROM ingest_run") == 0
    )  # the daily import still catches up


def test_a_list_with_postings_is_left_alone(db_url, engine):
    import_experience(db_url)
    load(db_url, engine)

    with pytest.raises(demo.DemoError, match="empty list only"):
        load(db_url, engine)

    assert count(engine, "SELECT count(*) FROM job_posting") == len(
        demo.read_jobs(demo.DEFAULT_FILE)
    )


def test_without_experience_nothing_is_loaded(db_url, engine):
    with pytest.raises(demo.DemoError, match="experience import"):
        load(db_url, engine)

    assert count(engine, "SELECT count(*) FROM job_posting") == 0


def test_an_interrupted_screening_leaves_nothing_behind(db_url, engine, monkeypatch):
    import_experience(db_url)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(demo, "screen_postings", interrupted)
    with pytest.raises(KeyboardInterrupt):
        load(db_url, engine)

    assert count(engine, "SELECT count(*) FROM job_posting") == 0


def test_nothing_is_loaded_while_an_import_runs(db_url, engine):
    import_experience(db_url)

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as running:
        assert ingest_repo.try_lock(running)
        with pytest.raises(demo.DemoError, match="import is running"):
            load(db_url, engine)
        ingest_repo.unlock(running)

    assert count(engine, "SELECT count(*) FROM job_posting") == 0


@pytest.mark.parametrize("content", ["title: x", "- title: only", "- just text", ": ["])
def test_a_broken_file_is_refused(tmp_path, content):
    path = tmp_path / "postings.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(demo.DemoError):
        demo.read_jobs(path)
