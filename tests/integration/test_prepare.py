"""Prepare an application end to end with a scripted model (P5-4, P5-5 service side).

The model parses the demo JD, judges the fit, writes a resume from the items it is shown and the
judge says YES to what is cited. The database, the experience seed, Typst and the budget guard are
real. No tokens are spent.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from render_support import FONT_DIR, MISSING
from sqlalchemy import text

from jobagent.agents.claim import BulletVerdict, ClaimVerdicts, StatementVerdict
from jobagent.agents.resume import DraftBullet, DraftEntry, DraftOutput
from jobagent.llm import PromptLibrary
from jobagent.llm.base import LLMConnectionError, LLMUsage, StructuredResult
from jobagent.retrieval.compat import EmbeddingMismatchError
from jobagent.retrieval.embedder import EmbedderConnectionError, FakeEmbedder
from jobagent.services import budget, database, prepare
from jobagent.services import experience as experience_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import resume as resume_repo
from tests.integration.conftest import create_database
from tests.integration.test_paste_jd import GOOD, JD_EN, Pipeline, answer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(MISSING, reason="typst or the Noto Sans TC fonts are not installed"),
]

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
LIBRARY = PromptLibrary(REPO / "prompts")
NOW = datetime(2026, 12, 13, 4, 0, tzinfo=UTC)
LLM = LLMSettings(main_model="claude-sonnet-5-5", judge_model="claude-haiku-5-5")


class Flow(Pipeline):
    """Parses and judges like Pipeline, and also writes and judges resumes."""

    def __init__(self, *, fail_resume_times=0):
        super().__init__(answer(*GOOD))
        self.fail_resume_times = fail_resume_times
        self.draft_calls = 0

    def structured(self, system, user_blocks, schema, *, model, effort=None, max_tokens):
        usage = LLMUsage(1, 1, model, "end_turn")
        if schema is DraftOutput:
            self.draft_calls += 1
            if self.draft_calls <= self.fail_resume_times:
                raise LLMConnectionError("fake", "network down")
            blocks = {b.label: b.text for b in user_blocks if hasattr(b, "label")}
            items = [
                i
                for i in json.loads(blocks["items"])
                if i["kind"] in ("achievement", "project") and i.get("status", "done") == "done"
            ]
            entries = json.loads(blocks["plan"])["entries"]
            lines = [(i["text"].rstrip("."), i["id"]) for i in items]
            out = []
            for n in range(entries):
                chunk = [lines[(n * 4 + k) % len(lines)] for k in range(4)]
                out.append(
                    DraftEntry(
                        title="Engineer",
                        organisation="Demo Org",
                        period="2023 - 2024",
                        bullets=[DraftBullet(text=t, source_item_ids=[i]) for t, i in chunk],
                    )
                )
            return StructuredResult(DraftOutput(skills=["Python"], experience=out), usage)
        if schema is ClaimVerdicts:
            payload = json.loads(
                next(b.text for b in user_blocks if getattr(b, "label", "") == "claims")
            )
            return StructuredResult(
                ClaimVerdicts(
                    bullets=[
                        BulletVerdict(
                            bullet_index=c["index"],
                            covers_full_bullet=True,
                            statements=[
                                StatementVerdict(
                                    statement=c["bullet"],
                                    verdict="YES",
                                    evidence_item_ids=[s["id"] for s in c["sources"]],
                                    reason="stated",
                                )
                            ],
                        )
                        for c in payload
                    ]
                ),
                usage,
            )
        return super().structured(
            system, user_blocks, schema, model=model, effort=effort, max_tokens=max_tokens
        )


@pytest.fixture(scope="module")
def db_url(postgres_admin_url):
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
        conn.execute(text("ALTER TABLE resume_version DISABLE TRIGGER USER"))
        conn.execute(text("TRUNCATE job_posting, budget_reservation, llm_call CASCADE"))
        conn.execute(text("ALTER TABLE resume_version ENABLE TRIGGER USER"))
    engine.dispose()


@pytest.fixture
def settings(db_url, tmp_path):
    profile = tmp_path / "profile.yaml"
    profile.write_text("name: Demo Engineer\ncontact:\n  - demo@example.com\n")
    return Settings(database_url=db_url, data_dir=tmp_path, profile_file=profile, font_dir=FONT_DIR,
                    demo_mode=True)  # fmt: skip


def add_posting(engine, *, triage="shortlisted", jd=None):
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO job_posting "
                "(source, company, title, dedupe_key, triage_status, jd_text) "
                "VALUES ('manual','Initech','Backend Engineer', :k, :t, :j) RETURNING id"
            ),
            {"k": f"i|{triage}|{jd}", "t": triage, "j": jd},
        ).scalar_one()


def begin(settings, engine, pid, *, llm=LLM, confirm=False, jd_text=None):
    return prepare.begin(settings, llm, engine, pid, confirm=confirm, jd_text=jd_text, now=NOW)


def run_it(settings, engine, pid, flow, started, *, llm=LLM):
    return prepare.execute(
        settings, llm, flow, LIBRARY, FakeEmbedder(), engine, pid, started.run_id,
        started.reservation_id, as_of=NOW.date(), include_private=False, now=NOW,
    )  # fmt: skip


def reserved(engine):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM budget_reservation WHERE released_at IS NULL")
        ).scalar_one()


def test_a_full_run_parses_assesses_and_drafts_then_releases_its_money(settings, engine):
    pid = add_posting(engine)
    started = begin(settings, engine, pid, jd_text=JD_EN)
    assert started.state == "running" and started.estimate_usd > 0
    assert [s.status for s in started.steps] == ["pending"] * 3
    assert reserved(engine) == 1

    done = run_it(settings, engine, pid, Flow(), started)

    assert done.state == "done", done.steps
    assert [s.status for s in done.steps] == ["ok", "ok", "ok"]
    assert done.resume_version_id is not None
    with engine.connect() as conn:
        assert resume_repo.get(conn, done.resume_version_id).status == "draft"
    assert reserved(engine) == 0  # always released


def test_the_pasted_jd_is_saved_even_when_the_run_is_refused(settings, engine):
    pid = add_posting(engine)
    tiny = LLM.model_copy(update={"daily_llm_budget_usd": Decimal("0.0001")})
    with pytest.raises(prepare.OverBudgetError) as caught:
        begin(settings, engine, pid, llm=tiny, jd_text=JD_EN)
    assert caught.value.estimate_usd > 0
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT jd_text FROM job_posting WHERE id = :p"), {"p": pid}
        ).scalar_one()
    assert reserved(engine) == 0


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [({"triage": "new"}, prepare.NotShortlistedError), ({}, prepare.NoJDError)],
)
def test_refusals_before_anything_is_spent(settings, engine, kwargs, error):
    pid = add_posting(engine, **kwargs)
    with pytest.raises(error):
        begin(settings, engine, pid)
    assert reserved(engine) == 0


def test_a_missing_posting_is_not_found(settings, engine):
    with pytest.raises(prepare.PostingNotFoundError):
        begin(settings, engine, 424242)


def test_the_fourth_run_of_the_day_needs_confirmation(settings, engine):
    llm = LLM.model_copy(update={"prepare_confirm_after": 1})
    first, second = add_posting(engine, jd=JD_EN), add_posting(engine, jd="other jd text here")
    begin(settings, engine, first, llm=llm)
    with pytest.raises(prepare.NeedsConfirmationError) as caught:
        begin(settings, engine, second, llm=llm)
    assert caught.value.estimate_usd > 0
    assert begin(settings, engine, second, llm=llm, confirm=True).state == "running"


def test_two_requests_for_one_posting_start_only_one_run(settings, engine):
    from concurrent.futures import ThreadPoolExecutor

    pid = add_posting(engine, jd=JD_EN)

    def go(_):
        try:
            return begin(settings, engine, pid).run_id
        except prepare.AlreadyRunningError:
            return "refused"

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(go, range(3)))
    assert sum(r != "refused" for r in results) == 1
    assert reserved(engine) == 1


def test_a_retry_after_a_failure_repeats_only_the_failed_step(settings, engine):
    pid = add_posting(engine)
    flow = Flow(fail_resume_times=1)  # the first resume call fails (a network error is not retried)
    first = run_it(settings, engine, pid, flow, begin(settings, engine, pid, jd_text=JD_EN))
    assert first.state == "failed"
    assert [s.status for s in first.steps] == ["ok", "ok", "failed"]
    assert "could not be reached" in first.steps[2].error
    parse_calls, judge_calls = flow.parse_calls, flow.calls
    assert reserved(engine) == 0

    retry_start = begin(settings, engine, pid)
    assert [s.status for s in retry_start.steps] == ["skipped", "skipped", "pending"]
    assert retry_start.estimate_usd < first.estimate_usd  # only the resume step is estimated
    done = run_it(settings, engine, pid, flow, retry_start)

    assert done.state == "done", done.steps
    assert [s.status for s in done.steps] == ["skipped", "skipped", "ok"]
    assert flow.parse_calls == parse_calls  # the JD was not parsed again
    assert flow.calls == judge_calls  # nor was the fit assessed again


def test_a_parse_that_needs_review_stops_for_a_person(settings, engine):
    from tests.integration.test_paste_jd import BAD

    pid = add_posting(engine)
    flow = Flow()
    flow.answers = [answer(*GOOD, BAD)]
    stopped = run_it(settings, engine, pid, flow, begin(settings, engine, pid, jd_text=JD_EN))
    assert stopped.state == "needs_input"
    assert [s.status for s in stopped.steps] == ["needs_input", "pending", "pending"]
    assert reserved(engine) == 0


def test_a_run_that_never_finished_is_reported_failed_after_a_while(settings, engine):
    pid = add_posting(engine, jd=JD_EN)
    started = begin(settings, engine, pid)
    later = NOW + prepare.STALE_AFTER + prepare.timedelta(minutes=1)
    stale = prepare.status(engine, pid, now=later)
    assert stale.state == "failed" and "interrupted" in stale.steps[0].error
    assert started.run_id == stale.run_id


def test_estimate_counts_only_the_remaining_steps():
    full = prepare.estimate(LLM, ["parse", "assess", "resume"])
    assert prepare.estimate(LLM, ["resume"]) < full
    assert prepare.estimate(LLM, ["resume"]) > 0
    assert budget  # the same guard the rest of the system uses


def test_a_step_that_fails_on_the_embedder_says_what_to_do():
    mismatch = EmbeddingMismatchError("stored vectors differ; run `jobagent embeddings rebuild`")
    assert "embeddings rebuild" in prepare._message(mismatch)
    down = EmbedderConnectionError("cannot reach the embedder: ConnectError")
    assert prepare._message(down) == "the embedding service is not available"
