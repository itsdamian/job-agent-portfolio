"""Generate, review and approve a resume end to end (P4-10).

A real database, the demo seed, the real Typst PDF and DOCX, and a scripted model. No tokens spent.
"""

import io
from decimal import Decimal
from pathlib import Path

import pytest
from pypdf import PdfReader
from render_support import FONT_DIR, MISSING
from sqlalchemy import text

from jobagent.agents.claim import BulletVerdict, ClaimVerdicts, StatementVerdict
from jobagent.agents.resume import DraftBullet, DraftEntry, DraftOutput
from jobagent.core.fit import Match
from jobagent.llm import PromptLibrary
from jobagent.llm.fake import FakeProvider
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.services import resume as svc
from jobagent.services.snapshots import read_verified
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import fit as fit_repo
from jobagent.storage.repos import resume as repo
from tests.integration.conftest import create_database

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(MISSING, reason="typst or the Noto Sans TC fonts are not installed"),
]

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
LIBRARY = PromptLibrary(REPO / "prompts")
LLM = LLMSettings(main_model="claude-sonnet-5-5", judge_model="gpt-5-judge")

LATENCY = (
    "Rewrote the shipment tracking API in Python with FastAPI, "
    "cutting p95 latency from 300 ms to 25 ms"
)
KAFKA = (
    "Introduced Kafka to stream shipment status events between 6 services, "
    "replacing nightly batch syncs"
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
        conn.execute(text("ALTER TABLE resume_version DISABLE TRIGGER resume_version_immutable"))
        conn.execute(text("TRUNCATE job_posting CASCADE"))
        conn.execute(text("ALTER TABLE resume_version ENABLE TRIGGER resume_version_immutable"))
    engine.dispose()


@pytest.fixture
def settings(db_url, tmp_path):
    profile = tmp_path / "profile.yaml"
    profile.write_text("name: Demo Engineer\ncontact:\n  - demo@example.com\n  - Taipei\n")
    return Settings(
        database_url=db_url,
        data_dir=tmp_path,
        profile_file=profile,
        font_dir=FONT_DIR,
    )


@pytest.fixture
def posting(engine):
    """A posting with a parsed JD, one hard requirement and an assessment citing two items."""
    with engine.begin() as conn:
        pid = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, jd_text, jd_status, "
                "jd_parse_status) VALUES ('manual','Initech','Backend Engineer','i|b',"
                "'We need Python and Kafka experience.','full','parsed') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                "INSERT INTO job_requirement (posting_id, text, source_span, type, category) "
                "VALUES (:p, 'Python', 'We need Python', 'hard', 'language') RETURNING id"
            ),
            {"p": pid},
        ).scalar_one()
        fit_repo.insert_assessment(
            conn,
            pid,
            overall_score=80,
            recommendation="apply",
            summary="Good fit.",
            window="recent_only",
            recent_years=Decimal("3"),
            total_years=Decimal("6"),
            model="m",
            prompt_version="p",
            used_private=False,
            matches=(
                Match(rid, "met", ("dfc-tracking-api-latency", "dfc-kafka-events"), "ok", "model"),
            ),
        )
    return pid


def entry(*bullets, title="Backend Engineer", org="Demo Freight Co.", period="2019 - 2022"):
    return DraftEntry(
        title=title,
        organisation=org,
        period=period,
        bullets=[DraftBullet(text=t, source_item_ids=[i]) for t, i in bullets],
    )


def good_draft():
    """Six entries, 21 bullets: measured to fill the page to within the 12% foot limit."""
    lines = [
        (LATENCY, "dfc-tracking-api-latency"),
        (KAFKA, "dfc-kafka-events"),
        (LATENCY + " again", "dfc-tracking-api-latency"),
        (KAFKA + " again", "dfc-kafka-events"),
    ]
    entries = [entry(*lines[: 4 if n < 3 else 3]) for n in range(6)]
    return DraftOutput(
        headline="Backend engineer", skills=["Python", "FastAPI", "Kafka"], experience=entries
    )


def verdicts(draft):
    """The judge says YES to every bullet, citing the item the bullet cites."""
    out = []
    n = 0
    for e in draft.experience:
        for b in e.bullets:
            out.append(
                BulletVerdict(
                    bullet_index=n,
                    covers_full_bullet=True,
                    statements=[
                        StatementVerdict(
                            statement=b.text,
                            verdict="YES",
                            evidence_item_ids=list(b.source_item_ids),
                            reason="stated in the item",
                        )
                    ],
                )
            )
            n += 1
    return ClaimVerdicts(bullets=out)


def scripted(draft=None):
    model = FakeProvider()
    draft = draft or good_draft()
    model.register(draft, schema=DraftOutput)
    # one answer per chunk of ten bullets (the judge asks ten at a time)
    full = verdicts(draft).bullets
    for start in range(0, len(full), 10):
        chunk = [
            b.model_copy(update={"bullet_index": b.bullet_index}) for b in full[start : start + 10]
        ]
        model.register(
            ClaimVerdicts(bullets=chunk), schema=ClaimVerdicts, contains=f'"index": {start},'
        )
    return model


def generate(settings, engine, posting, model, **kw):
    return svc.generate_resume(settings, LLM, model, LIBRARY, engine, posting, **kw)


def act(settings, engine, rid, model, **kw):
    return svc.act_on_resume(settings, LLM, model, LIBRARY, engine, rid, **kw)


def test_generate_stops_for_review_and_nothing_is_a_snapshot_yet(settings, engine, posting):
    run = generate(settings, engine, posting, scripted())
    assert run.status == "awaiting_approval" and run.can_approve, svc.describe(run)
    assert (
        run.content.name == "Demo Engineer"
        and run.content.education[0].organisation == "Example University"
    )
    assert run.layout["pages"] == 1 and run.layout["foot_whitespace"] <= 0.12
    with engine.connect() as conn:
        row = repo.get(conn, run.resume_id)
    assert row.status == "draft" and row.content is not None and row.pdf_path is None
    assert not (settings.data_dir / "snapshots").exists()


def test_approving_from_another_connection_makes_a_verified_snapshot(settings, engine, posting):
    run = generate(settings, engine, posting, scripted())
    approved = act(
        settings, engine, run.resume_id, FakeProvider(), action="approve"
    )  # no model needed
    assert approved.status == "approved" and approved.snapshot is not None

    with engine.connect() as conn:
        row = repo.get(conn, run.resume_id)
    assert row.status == "approved" and row.source_record["model"] == "claude-sonnet-5-5"
    pdf = read_verified(settings.data_dir, row, "pdf")
    docx = read_verified(settings.data_dir, row, "docx")
    assert len(PdfReader(io.BytesIO(pdf)).pages) == 1 and docx[:2] == b"PK"
    assert {i["id"] for i in row.source_record["items"]} == {
        "dfc-tracking-api-latency",
        "dfc-kafka-events",
    }
    assert row.source_record["jd_sha256"]


def test_a_second_generation_adds_a_new_draft_and_keeps_the_snapshot(settings, engine, posting):
    first = generate(settings, engine, posting, scripted())
    act(settings, engine, first.resume_id, FakeProvider(), action="approve")
    second = generate(settings, engine, posting, scripted())
    assert second.resume_id != first.resume_id
    with engine.connect() as conn:
        assert repo.get(conn, first.resume_id).status == "approved"
        assert repo.get(conn, second.resume_id).status == "draft"


def test_an_approved_resume_cannot_be_acted_on_again(settings, engine, posting):
    run = generate(settings, engine, posting, scripted())
    act(settings, engine, run.resume_id, FakeProvider(), action="approve")
    with pytest.raises(svc.ResumeError, match="already approved"):
        act(settings, engine, run.resume_id, FakeProvider(), action="approve")


def test_an_edit_that_adds_a_number_cannot_be_approved(settings, engine, posting):
    run = generate(settings, engine, posting, scripted())
    content = run.content.model_dump(mode="json")
    content["experience"][0]["bullets"][0]["text"] = LATENCY.replace("25 ms", "5 ms")
    edited = act(settings, engine, run.resume_id, scripted(), action="edit", content=content)
    assert edited.status == "awaiting_approval" and not edited.can_approve
    assert any(f["validator"] == "numbers_grounded" for f in edited.findings)
    refused = act(settings, engine, run.resume_id, FakeProvider(), action="approve")
    assert refused.status != "approved" and "cannot be approved" in (refused.notice or "")
    with engine.connect() as conn:
        assert repo.get(conn, run.resume_id).status == "draft"


def test_current_run_reads_the_saved_state_without_a_model(settings, engine, posting):
    run = generate(settings, engine, posting, scripted())
    again = svc.current_run(settings, engine, run.resume_id)
    assert again.status == "awaiting_approval" and again.content == run.content


def test_preview_renders_the_draft_on_demand(settings, engine, posting):
    run = generate(settings, engine, posting, scripted())
    assert svc.preview_pdf(settings, engine, run.resume_id).startswith(b"%PDF-")


def test_a_posting_without_an_assessment_is_refused_before_any_model_call(settings, engine):
    with engine.begin() as conn:
        pid = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, jd_text) "
                "VALUES ('manual','A','B','a|b','jd') RETURNING id"
            )
        ).scalar_one()
    model = FakeProvider()
    with pytest.raises(svc.NoAssessmentError):
        generate(settings, engine, pid, model)
    assert model.calls == []


def test_a_missing_profile_says_what_to_create(settings, engine, posting, tmp_path):
    settings = settings.model_copy(update={"profile_file": tmp_path / "nope.yaml"})
    with pytest.raises(svc.ProfileError, match="name: Ada Lovelace"):
        generate(settings, engine, posting, FakeProvider())


def test_demo_mode_never_offers_private_items(settings, engine, posting):
    settings = settings.model_copy(update={"demo_mode": True})
    model = scripted()
    generate(settings, engine, posting, model, include_private=True)
    shown = next(c for c in model.calls if c.schema is DraftOutput).user_text
    assert "sal-private-review" not in shown


def test_the_cli_runs_a_demo_posting_from_draft_to_snapshot(
    settings, engine, posting, db_url, monkeypatch
):
    """`resume generate`, `show` and `approve` end to end through the command line."""
    from types import SimpleNamespace

    from typer.testing import CliRunner

    from jobagent.cli.main import app
    from jobagent.services import runtime

    model = scripted()
    monkeypatch.setattr(
        runtime,
        "build_runtime",
        lambda settings_, llm_: SimpleNamespace(provider=model, library=LIBRARY, engine=engine),
    )
    for key, value in {
        "JOBAGENT_DATABASE_URL": db_url,
        "JOBAGENT_DATA_DIR": str(settings.data_dir),
        "JOBAGENT_PROFILE_FILE": str(settings.profile_file),
        "JOBAGENT_FONT_DIR": str(FONT_DIR),
        "JOBAGENT_MAIN_MODEL": "claude-sonnet-5-5",
        "JOBAGENT_JUDGE_MODEL": "gpt-5-judge",
    }.items():
        monkeypatch.setenv(key, value)
    runner = CliRunner()

    generated = runner.invoke(app, ["resume", "generate", str(posting)])
    assert generated.exit_code == 0, generated.output
    assert "awaiting_approval" in generated.output and "approvable" in generated.output

    with engine.connect() as conn:
        rid = conn.execute(text("SELECT max(id) FROM resume_version")).scalar_one()
    shown = runner.invoke(app, ["resume", "show", str(rid), "--json"])
    assert shown.exit_code == 0 and '"status": "awaiting_approval"' in shown.output

    approved = runner.invoke(app, ["resume", "approve", str(rid)])
    assert approved.exit_code == 0, approved.output
    assert "approved" in approved.output and f"snapshots/{rid}/resume.pdf" in approved.output
    assert (settings.data_dir / "snapshots" / str(rid) / "resume.docx").exists()

    again = runner.invoke(app, ["resume", "approve", str(rid)])
    assert again.exit_code == 1 and "already approved" in again.output
