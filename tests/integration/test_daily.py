"""The scheduled job end to end: import, then screen, on a real database."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from jobagent.agents.screen import ScreenReason
from jobagent.ingest.gmail import AlertEmail, GmailAuthError
from jobagent.ingest.parsers.base import ParserRegistry
from jobagent.llm import FakeProvider, LLMConnectionError, PromptLibrary
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import daily, database
from jobagent.services import experience as experience_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.files import LocalFileStore
from tests.integration.conftest import create_database
from tests.integration.test_ingest import LinePrefixParser, Mailbox, eml, li

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
MORNING = datetime(2026, 10, 13, 22, 30, tzinfo=UTC)  # 06:30 in Taipei


@pytest.fixture(scope="module")
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    experience_service.import_experience(
        DEMO_SEED, Settings(database_url=url), embedder=FakeEmbedder()
    )
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE ingest_run CASCADE"))
        conn.execute(text("TRUNCATE job_posting, alert_email CASCADE"))
    engine.dispose()


def deps(tmp_path, source, provider) -> daily.DailyDeps:
    return daily.DailyDeps(
        make_source=lambda: source,
        registry=ParserRegistry([LinePrefixParser("linkedin", "linkedin.com")]),
        store=LocalFileStore(tmp_path / "data"),
        provider=provider,
        library=PromptLibrary(REPO / "prompts"),
        embedder=FakeEmbedder(),
    )


def mail(message_id, body):
    return AlertEmail(message_id, "linkedin.com", MORNING, eml(body))


JOBS = mail("daily0001", f"Backend Engineer Kafka ; Acme ; {li('3912345678')}")


def run(db_url, engine, dependencies, **kwargs):
    return daily.run_daily(
        Settings(database_url=db_url),
        LLMSettings(),
        dependencies,
        now=lambda: MORNING,
        engine=engine,
        **kwargs,
    )


def test_import_then_screening(db_url, engine, tmp_path):
    provider = FakeProvider()
    provider.register(ScreenReason(reason="Matches your kafka experience."))

    result = run(db_url, engine, deps(tmp_path, Mailbox([JOBS]), provider))

    assert result.ingest.status == "succeeded" and result.ingest.new_jobs == 1
    assert result.screening is not None and result.screening.screened == 1
    assert result.screening_error is None
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM job_screening")).scalar_one() == 1


def test_running_again_adds_nothing(db_url, engine, tmp_path):
    provider = FakeProvider()
    provider.register(ScreenReason(reason="Matches your kafka experience."))
    box = Mailbox([JOBS])
    run(db_url, engine, deps(tmp_path, box, provider))

    again = run(db_url, engine, deps(tmp_path, box, provider))

    assert again.ingest.emails_processed == 0 and again.screening.screened == 0


def test_the_last_success_is_what_the_catch_up_rule_looks_at(db_url, engine, tmp_path):
    settings = Settings(database_url=db_url)
    assert daily.last_successful_import(settings, engine=engine) is None

    run(db_url, engine, deps(tmp_path, Mailbox([JOBS]), FakeProvider()))

    assert daily.last_successful_import(settings, engine=engine) == MORNING
    # a later failed run does not move it
    later = MORNING + timedelta(hours=5)
    failing = replace(
        deps(tmp_path, Mailbox(), FakeProvider()),
        make_source=lambda: (_ for _ in ()).throw(GmailAuthError("needs auth")),
    )
    with pytest.raises(GmailAuthError):
        daily.run_daily(settings, LLMSettings(), failing, now=lambda: later, engine=engine)
    assert daily.last_successful_import(settings, engine=engine) == MORNING


def test_a_missing_gmail_token_leaves_a_failed_run_for_the_home_page(db_url, engine, tmp_path):
    def no_token():
        raise GmailAuthError("no Gmail token yet; run `jobagent gmail auth`")

    broken = replace(deps(tmp_path, Mailbox(), FakeProvider()), make_source=no_token)

    with pytest.raises(GmailAuthError):
        run(db_url, engine, broken)

    with engine.connect() as conn:
        row = conn.execute(text("SELECT status, error, trigger FROM ingest_run")).one()
    assert (
        row.status == "failed" and "jobagent gmail auth" in row.error and row.trigger == "scheduled"
    )


def test_screening_trouble_does_not_undo_the_import(db_url, engine, tmp_path):
    provider = FakeProvider()
    provider.register(LLMConnectionError("model API down"), schema=ScreenReason)

    result = run(db_url, engine, deps(tmp_path, Mailbox([JOBS]), provider))

    assert result.ingest.status == "succeeded" and result.ingest.new_jobs == 1
    assert result.screening is None and result.screening_error == "LLMConnectionError"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM job_posting")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM job_screening")).scalar_one() == 0

    # the next run screens what is still waiting
    provider2 = FakeProvider()
    provider2.register(ScreenReason(reason="Matches your kafka experience."))
    nxt = run(db_url, engine, deps(tmp_path, Mailbox([JOBS]), provider2))
    assert nxt.ingest.emails_processed == 0 and nxt.screening.screened == 1


def test_without_an_api_key_the_daily_run_imports_and_screens_with_templates(
    db_url, engine, tmp_path
):
    from jobagent.llm.base import LLMConfigError

    provider = FakeProvider()
    provider.register(LLMConfigError("ANTHROPIC_API_KEY is not set"), schema=ScreenReason)

    result = run(db_url, engine, deps(tmp_path, Mailbox([JOBS]), provider))

    assert result.ingest.new_jobs == 1
    assert result.screening is not None and result.screening.screened == 1
    assert result.screening.model_unavailable is True and result.screening.template_reasons == 1
    assert result.screening_error is None  # a missing key is no longer a failure of the run
    with engine.connect() as conn:
        row = conn.execute(text("SELECT score, reason FROM job_screening")).one()
    assert row.reason.strip()
