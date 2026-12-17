"""Demo mode must never let a private experience item out (spec R8.8, plan K17).

There are four exits for experience content: retrieval, the REST API, MCP and the daily report.
Each test plants the same private item, shows it IS visible in a normal run (so the test can
fail) and is gone in demo mode.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from jobagent.agents.screen import ScreenReason
from jobagent.llm import LLMProvider, PromptLibrary
from jobagent.llm.base import LLMUsage, StructuredResult
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.services import jobs as jobs_service
from jobagent.services import screening as screening_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
PRIVATE_ID = "sal-private-review"
# Words that only the private item contains, so a search for them can only find it.
PRIVATE_QUERY = "top performance rating annual review cycle"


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


def _ids(hits) -> list[str]:
    return [h.id for h in hits]


# --- exit 1: retrieval -------------------------------------------------------------------------


def test_retrieval_returns_private_items_only_when_allowed_and_never_in_demo_mode(db_url, engine):
    normal = Settings(database_url=db_url)
    demo = Settings(database_url=db_url, demo_mode=True)
    kwargs = {"k": 10, "embedder": FakeEmbedder(), "engine": engine}

    assert PRIVATE_ID not in _ids(experience_service.search(normal, PRIVATE_QUERY, **kwargs))
    assert PRIVATE_ID in _ids(
        experience_service.search(normal, PRIVATE_QUERY, include_private=True, **kwargs)
    )
    # Asking for private items does not get them in demo mode.
    assert PRIVATE_ID not in _ids(
        experience_service.search(demo, PRIVATE_QUERY, include_private=True, **kwargs)
    )


# --- exits 2 and 4: the REST API and the daily list --------------------------------------------


def _posting_with_stale_private_match(engine) -> int:
    """A posting whose stored screening and assessment cite the private item, as they would if
    they were made before demo mode was switched on."""
    with engine.begin() as conn:
        posting_id = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, url, location, dedupe_key, "
                "triage_status, first_seen_at) VALUES ('linkedin', 'Acme', 'Backend', "
                "'https://x.example/1', 'Taipei', 'acme|backend', 'new', now()) RETURNING id"
            )
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO job_screening (posting_id, score, hard_filter_passed, "
                "hard_filter_reasons, matched_item_ids, reason, screen_version) "
                "VALUES (:p, 60, true, '{}', :m, 'ok', '1:0.6')"
            ),
            {"p": posting_id, "m": ["skill-python", PRIVATE_ID]},
        )
        requirement_id = conn.execute(
            text(
                "INSERT INTO job_requirement (posting_id, text, source_span, type, category) "
                "VALUES (:p, 'Python', 'Python', 'hard', 'framework') RETURNING id"
            ),
            {"p": posting_id},
        ).scalar_one()
        assessment_id = conn.execute(
            text(
                "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
                "recruiter_summary, career_window, recent_years, total_years, model, "
                "prompt_version, used_private) VALUES (:p, 70, 'apply', 's', 'recent_only', "
                "2, 5, 'm', 'p', true) RETURNING id"
            ),
            {"p": posting_id},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO requirement_match (assessment_id, requirement_id, verdict, "
                "evidence_item_ids, reason) VALUES (:a, :r, 'met', :e, 'why')"
            ),
            {"a": assessment_id, "r": requirement_id, "e": ["skill-python", PRIVATE_ID]},
        )
    return posting_id


def test_the_daily_list_and_job_detail_hide_stale_private_matches_in_demo_mode(engine):
    posting_id = _posting_with_stale_private_match(engine)

    def everything(include_private: bool) -> str:
        listing = jobs_service.list_jobs(
            engine, now=datetime.now(UTC), include_private=include_private
        )
        detail = jobs_service.get_job_detail(engine, posting_id, include_private=include_private)
        return repr(listing) + repr(detail)

    assert PRIVATE_ID in everything(include_private=True)
    assert PRIVATE_ID not in everything(include_private=False)


# --- exit 4 (writing side): screening never feeds a private item to the model in demo mode -----


class Spy(LLMProvider):
    """Records the experience the screener showed the model."""

    def __init__(self) -> None:
        self.shown: list[str] = []

    def structured(self, system, user_blocks, schema, *, model, effort=None, max_tokens):
        block = next(b for b in user_blocks if getattr(b, "label", "") == "posting")
        self.shown += [m["id"] for m in json.loads(block.text)["matched_experience"] if "id" in m]
        return StructuredResult(ScreenReason(reason="ok"), LLMUsage(1, 1, model, "end_turn"))


def test_screening_in_demo_mode_ignores_a_request_for_private_items(db_url, engine):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, url, location, dedupe_key, "
                "triage_status, first_seen_at, jd_text) VALUES ('linkedin', 'Acme', "
                ":title, 'https://x.example/2', 'Taipei', 'acme|review', 'new', now(), :jd)"
            ),
            {"title": PRIVATE_QUERY, "jd": PRIVATE_QUERY},
        )
    spy = Spy()
    screening_service.screen_pending(
        Settings(database_url=db_url, demo_mode=True),
        LLMSettings(),
        spy,
        PromptLibrary(REPO / "prompts"),
        FakeEmbedder(),
        include_private=True,
        engine=engine,
    )
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT matched_item_ids FROM job_screening")).scalars().all()

    assert PRIVATE_ID not in spy.shown
    assert all(PRIVATE_ID not in ids for ids in stored)


# --- exit 3: MCP -------------------------------------------------------------------------------


def test_mcp_tools_never_return_private_items_in_demo_mode(db_url, engine, tmp_path):
    import asyncio

    from mcp.client import Client

    from jobagent.mcp.server import build_server
    from jobagent.mcp.tools import McpDeps

    def server(demo: bool):
        return build_server(
            McpDeps(
                settings=Settings(database_url=db_url, demo_mode=demo, data_dir=tmp_path),
                llm_settings=LLMSettings(),
                provider=None,  # type: ignore[arg-type]  # search_experience never calls a model
                library=PromptLibrary(REPO / "prompts"),
                get_embedder=lambda: FakeEmbedder(),
                engine=engine,
                run_ingest=lambda: None,
            )
        )

    async def search(demo: bool) -> str:
        async with Client(server(demo)) as client:
            result = await client.call_tool("search_experience", {"query": PRIVATE_QUERY, "k": 20})
            return json.dumps(result.structured_content)

    assert PRIVATE_ID in asyncio.run(search(False))  # the item is there to be found
    assert PRIVATE_ID not in asyncio.run(search(True))  # and demo mode keeps it in
