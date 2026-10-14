"""First-pass screening on the demo seed in a real database (FakeEmbedder, scripted model)."""

import json
from pathlib import Path

import pytest
from sqlalchemy import text

from jobagent.agents.screen import ScreenReason
from jobagent.core.preference import JobPreference
from jobagent.llm import FakeProvider, LLMProvider, PromptLibrary
from jobagent.llm.base import LLMUsage, StructuredResult
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.services import screening as screening_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import preference as preference_repo
from jobagent.storage.repos import screening as repo
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
LIBRARY = PromptLibrary(REPO / "prompts")


class TagReader(LLMProvider):
    """A model that behaves: it names the first tag of the first matched item."""

    def __init__(self) -> None:
        self.calls = 0

    def structured(self, system, user_blocks, schema, *, model, effort=None, max_tokens):
        self.calls += 1
        block = next(b for b in user_blocks if getattr(b, "label", "") == "posting")
        matched = json.loads(block.text)["matched_experience"]
        reason = f"Matches your {matched[0]['tags'][0]} experience."
        return StructuredResult(ScreenReason(reason=reason), LLMUsage(1, 1, model, "end_turn"))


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
        conn.execute(text("TRUNCATE job_posting CASCADE"))
        conn.execute(text("DELETE FROM job_preference"))
    engine.dispose()


def add_posting(
    engine, title, company="Acme", *, triage="new", location=None, snippet=None, salary=None
):
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, location, snippet, salary_text, "
                "dedupe_key, triage_status) VALUES ('linkedin', :c, :t, :l, :s, :sal, :k, :tr) "
                "RETURNING id"
            ),
            {
                "c": company,
                "t": title,
                "l": location,
                "s": snippet,
                "sal": salary,
                "k": f"{company}|{title}",
                "tr": triage,
            },
        ).scalar_one()


def run(db_url, engine, provider, **kwargs):
    return screening_service.screen_pending(
        Settings(database_url=db_url),
        LLMSettings(),
        provider,
        LIBRARY,
        FakeEmbedder(),
        engine=engine,
        **kwargs,
    )


def screenings(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM job_screening ORDER BY id")).mappings().all()


def test_new_postings_are_screened_once(db_url, engine):
    strong = add_posting(
        engine, "Backend Engineer Kafka FastAPI PostgreSQL", snippet="Python services"
    )
    other = add_posting(engine, "Pastry Chef", company="Bakery")

    summary = run(db_url, engine, TagReader())

    assert summary.screened == 2 and summary.filtered_out == 0
    rows = {r["posting_id"]: r for r in screenings(engine)}
    assert set(rows) == {strong, other}
    for row in rows.values():
        assert 0 <= row["score"] <= 100 and row["hard_filter_passed"] is True
        assert row["hard_filter_reasons"] == [] and row["reason"]
        assert row["screen_version"].startswith("1:0.6")
    # the strong posting shares words with the demo seed: its matches include real items
    assert rows[strong]["matched_item_ids"]
    with engine.connect() as conn:
        ids = {r[0] for r in conn.execute(text("SELECT id FROM experience_item"))}
    assert set(rows[strong]["matched_item_ids"]) <= ids

    again = run(db_url, engine, TagReader())

    assert again.screened == 0 and len(screenings(engine)) == 2  # nothing is screened twice


def test_only_new_postings_are_screened(db_url, engine):
    new = add_posting(engine, "Backend Engineer")
    for status in ("seen", "shortlisted", "dismissed"):
        add_posting(engine, f"Backend Engineer {status}", triage=status)

    run(db_url, engine, TagReader())

    assert [r["posting_id"] for r in screenings(engine)] == [new]


def test_filtered_postings_stay_with_their_reasons_and_cost_no_model_call(db_url, engine):
    with engine.begin() as conn:
        preference_repo.insert_if_absent(
            conn,
            JobPreference(
                exclude_keywords=["intern"],
                exclude_companies=["Evil Corp"],
                hard_filters=["exclude_keywords", "exclude_companies"],
            ),
        )
    keep = add_posting(engine, "Backend Engineer", snippet="Python and Kafka")
    intern = add_posting(engine, "Backend Intern")
    evil = add_posting(engine, "Backend Engineer", company="Evil Corp Inc.")
    provider = TagReader()

    summary = run(db_url, engine, provider)

    rows = {r["posting_id"]: r for r in screenings(engine)}
    assert summary.screened == 3 and summary.filtered_out == 2
    assert rows[keep]["hard_filter_passed"] is True
    assert rows[intern]["hard_filter_passed"] is False
    assert rows[intern]["hard_filter_reasons"] == ["mentions the excluded keyword 'intern'"]
    assert rows[intern]["reason"].startswith("Filtered out:")
    assert rows[evil]["hard_filter_reasons"] == ["the company 'Evil Corp' is excluded"]
    with engine.connect() as conn:  # still in the table, still new: the list can show them
        assert conn.execute(text("SELECT count(*) FROM job_posting")).scalar_one() == 3
    assert provider.calls <= 1  # only the posting that passed can reach the model


def test_the_search_direction_changes_the_score(db_url, engine):
    posting_id = add_posting(engine, "Backend Engineer", location="Tokyo")
    run(db_url, engine, TagReader())
    with engine.begin() as conn:
        preference_repo.insert_if_absent(
            conn, JobPreference(title_keywords=["backend"], locations=["Tokyo"])
        )

    screening_service.screen_postings(
        Settings(database_url=db_url), LLMSettings(), TagReader(), LIBRARY, FakeEmbedder(),
        [posting_id], engine=engine,
    )  # fmt: skip

    first, second = screenings(engine)
    assert second["id"] > first["id"] and second["score"] > first["score"]
    with engine.connect() as conn:
        assert repo.latest(conn, posting_id)["id"] == second["id"]


def test_no_new_postings_is_a_quiet_no_op(db_url, engine):
    provider = FakeProvider()

    summary = run(db_url, engine, provider)

    assert (summary.screened, summary.model_reasons) == (0, 0) and provider.calls == []


def test_the_relevance_weight_comes_from_the_settings(db_url, engine):
    add_posting(engine, "Backend Engineer Kafka")
    settings = Settings(database_url=db_url, screen_relevance_weight=0.25)

    screening_service.screen_pending(
        settings, LLMSettings(), TagReader(), LIBRARY, FakeEmbedder(), engine=engine
    )

    assert screenings(engine)[0]["screen_version"].startswith("1:0.25")
