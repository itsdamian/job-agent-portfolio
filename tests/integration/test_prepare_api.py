"""The whole flow over HTTP (P5-5 to P5-8): candidate, prepare, review, approve, download, applied.

Real database, Typst and budget guard; a scripted model. The failure and retry paths are walked
once too. No tokens are spent.
"""

import io
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from render_support import FONT_DIR, MISSING
from sqlalchemy import text

from jobagent.api.app import ApiDeps, create_app
from jobagent.llm import PromptLibrary
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.services.snapshots import file_stem, sha256_hex
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database
from tests.integration.test_paste_jd import JD_EN
from tests.integration.test_prepare import Flow

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(MISSING, reason="typst or the Noto Sans TC fonts are not installed"),
]

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
NOW = datetime(2026, 12, 13, 4, 0, tzinfo=UTC)
TOKEN = "tok-0123456789abcdef0123"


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


def make_client(db_url, engine, tmp_path, flow=None, *, llm=None, **settings_kw):
    profile = tmp_path / "profile.yaml"
    profile.write_text("name: Demo Engineer\ncontact:\n  - demo@example.com\n")
    settings = Settings(
        database_url=db_url, data_dir=tmp_path, profile_file=profile, font_dir=FONT_DIR,
        demo_mode=True, **settings_kw,
    )  # fmt: skip
    deps = ApiDeps(
        settings=settings,
        llm_settings=llm
        or LLMSettings(
            main_model="claude-sonnet-5-5",
            judge_model="gpt-5-judge",
            anthropic_api_key="sk-ant-test-key-0123456789",
            openai_api_key="sk-test-0123456789",
        ),  # fmt: skip
        provider=flow or Flow(),
        library=PromptLibrary(REPO / "prompts"),
        get_embedder=lambda: FakeEmbedder(),
        engine=engine,
        start_ingest=lambda: None,
        now=lambda: NOW,
        today=lambda: date(2026, 12, 13),
        probe_embedder=lambda: "ok",
    )
    return TestClient(create_app(deps), raise_server_exceptions=False)


@pytest.fixture
def client(db_url, engine, tmp_path):
    return make_client(db_url, engine, tmp_path)


def add_posting(engine, *, company="Initech", title="Backend Engineer", triage="shortlisted"):
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, triage_status) "
                "VALUES ('manual', :c, :t, :k, :tr) RETURNING id"
            ),
            {"c": company, "t": title, "k": f"{company}|{title}", "tr": triage},
        ).scalar_one()


def prepare(client, pid, **kw):
    return client.post(f"/api/jobs/{pid}/prepare", **kw)


def test_the_whole_flow_candidate_to_applied(client, engine):
    pid = add_posting(engine)

    started = prepare(client, pid, json={"jd_text": JD_EN})
    assert started.status_code == 202, started.text
    assert float(started.json()["estimate_usd"]) > 0

    polled = client.get(f"/api/jobs/{pid}/prepare").json()
    assert polled["state"] == "done" and [s["status"] for s in polled["steps"]] == ["ok"] * 3
    rid = polled["resume_version_id"]

    review = client.get(f"/api/jobs/{pid}/resume/{rid}").json()
    assert review["status"] == "awaiting_approval" and review["can_approve"] is True
    assert review["layout"]["pages"] == 1 and review["content"]["name"] == "Demo Engineer"
    assert client.get(f"/api/jobs/{pid}/snapshots").json() == []  # nothing downloadable yet
    preview = client.get(f"/api/jobs/{pid}/resume/{rid}/preview.pdf")
    assert preview.status_code == 200 and preview.content.startswith(b"%PDF")
    assert client.get(f"/api/snapshots/{rid}/pdf").status_code == 404  # a draft has no files

    approved = client.post(f"/api/jobs/{pid}/resume/{rid}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved" and approved.json()["snapshot_id"] == rid

    listed = client.get(f"/api/jobs/{pid}/snapshots").json()
    assert [s["id"] for s in listed] == [rid]
    pdf = client.get(f"/api/snapshots/{rid}/pdf")
    docx = client.get(f"/api/snapshots/{rid}/docx")
    source = client.get(f"/api/snapshots/{rid}/source")
    assert sha256_hex(pdf.content) == listed[0]["pdf_sha256"]
    assert sha256_hex(docx.content) == listed[0]["docx_sha256"]
    assert pdf.headers["content-type"] == "application/pdf"
    assert source.json()["resume_version_id"] == rid
    assert (
        file_stem("Initech", "Backend Engineer", date(2026, 12, 13))
        in pdf.headers["content-disposition"]
    )

    archive = client.get("/api/snapshots.zip")
    assert archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert len(z.namelist()) == 3 and z.testzip() is None

    applied = client.put(
        f"/api/jobs/{pid}/application", json={"status": "applied", "resume_version_id": rid}
    )
    assert applied.status_code == 200 and applied.json()["resume_version_id"] == rid


def test_the_failure_path_and_its_retry(db_url, engine, tmp_path):
    client = make_client(db_url, engine, tmp_path, Flow(fail_resume_times=1))
    pid = add_posting(engine)
    assert prepare(client, pid, json={"jd_text": JD_EN}).status_code == 202
    failed = client.get(f"/api/jobs/{pid}/prepare").json()
    assert failed["state"] == "failed" and failed["steps"][2]["status"] == "failed"

    assert prepare(client, pid).status_code == 202  # retry: nothing to paste again
    done = client.get(f"/api/jobs/{pid}/prepare").json()
    assert done["state"] == "done"
    assert [s["status"] for s in done["steps"]] == ["skipped", "skipped", "ok"]


def test_the_cost_gate_answers_with_the_estimate_and_confirm_continues(db_url, engine, tmp_path):
    llm = LLMSettings(
        main_model="claude-sonnet-5-5", judge_model="gpt-5-judge", prepare_confirm_after=1,
        anthropic_api_key="sk-ant-test-key-0123456789", openai_api_key="sk-test-0123456789",
    )  # fmt: skip
    client = make_client(db_url, engine, tmp_path, llm=llm)
    first, second = add_posting(engine, title="A"), add_posting(engine, title="B")
    assert prepare(client, first, json={"jd_text": JD_EN}).status_code == 202

    gated = prepare(client, second, json={"jd_text": JD_EN})
    assert gated.status_code == 409
    error = gated.json()["error"]
    assert error["code"] == "needs_confirmation" and float(error["estimate_usd"]) > 0
    assert prepare(client, second, params={"confirm": "true"}).status_code == 202


def test_over_budget_is_refused_with_the_estimate(db_url, engine, tmp_path):
    from decimal import Decimal

    llm = LLMSettings(
        main_model="claude-sonnet-5-5", judge_model="gpt-5-judge",
        daily_llm_budget_usd=Decimal("0.0001"),
        anthropic_api_key="sk-ant-test-key-0123456789", openai_api_key="sk-test-0123456789",
    )  # fmt: skip
    client = make_client(db_url, engine, tmp_path, llm=llm)
    pid = add_posting(engine)
    refused = prepare(client, pid, json={"jd_text": JD_EN})
    assert refused.status_code == 402 and refused.json()["error"]["code"] == "over_budget"


def test_without_a_usable_key_prepare_is_unavailable_and_costs_nothing(db_url, engine, tmp_path):
    client = make_client(db_url, engine, tmp_path, llm=LLMSettings())
    pid = add_posting(engine)
    refused = prepare(client, pid, json={"jd_text": JD_EN})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "feature_unavailable"


def test_refusals_and_not_found(client, engine):
    new = add_posting(engine, triage="new", title="N")
    assert (
        prepare(client, new, json={"jd_text": JD_EN}).json()["error"]["code"] == "not_shortlisted"
    )
    bare = add_posting(engine, title="No JD")
    assert prepare(client, bare).json()["error"]["code"] == "no_jd"
    assert prepare(client, 999999).status_code == 404
    assert client.get("/api/jobs/999999/prepare").status_code == 404
    assert client.get(f"/api/jobs/{bare}/prepare").json()["state"] == "none"


def test_a_resume_of_another_posting_is_not_reachable(client, engine):
    a, b = add_posting(engine, title="A"), add_posting(engine, title="B")
    prepare(client, a, json={"jd_text": JD_EN})
    rid = client.get(f"/api/jobs/{a}/prepare").json()["resume_version_id"]
    assert client.get(f"/api/jobs/{b}/resume/{rid}").status_code == 404
    assert client.post(f"/api/jobs/{b}/resume/{rid}/approve").status_code == 404
    assert client.get(f"/api/snapshots/{rid}/bogus").status_code == 404


def test_edit_that_adds_a_number_cannot_be_approved_over_http(client, engine):
    pid = add_posting(engine)
    prepare(client, pid, json={"jd_text": JD_EN})
    rid = client.get(f"/api/jobs/{pid}/prepare").json()["resume_version_id"]
    content = client.get(f"/api/jobs/{pid}/resume/{rid}").json()["content"]
    content["experience"][0]["bullets"][0]["text"] += " and saved 9999 hours"
    edited = client.post(f"/api/jobs/{pid}/resume/{rid}/edit", json={"content": content}).json()
    assert edited["can_approve"] is False
    assert any(f["validator"] == "numbers_grounded" for f in edited["findings"])
    refused = client.post(f"/api/jobs/{pid}/resume/{rid}/approve").json()
    assert refused["status"] != "approved" and "cannot be approved" in refused["notice"]
    assert client.get(f"/api/jobs/{pid}/snapshots").json() == []


def test_downloads_use_a_safe_file_name(client, engine):
    pid = add_posting(engine, company='A/B"; rm -rf', title="Backend\r\nEngineer 後端")
    prepare(client, pid, json={"jd_text": JD_EN})
    rid = client.get(f"/api/jobs/{pid}/prepare").json()["resume_version_id"]
    client.post(f"/api/jobs/{pid}/resume/{rid}/approve")
    header = client.get(f"/api/snapshots/{rid}/pdf").headers["content-disposition"]
    assert (
        "\r" not in header and "\n" not in header and '"' not in header and "/" not in header[20:]
    )
    assert "rm" in header and ";" not in header.split("filename*=")[1]


def test_no_snapshots_gives_an_explicit_empty_answer(client):
    gone = client.get("/api/snapshots.zip")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "no_snapshots"


def test_everything_needs_the_token_when_auth_is_on(db_url, engine, tmp_path):
    client = make_client(db_url, engine, tmp_path, auth_mode="token", api_token=TOKEN)
    pid = add_posting(engine)
    paths = [
        ("get", f"/api/jobs/{pid}/prepare"), ("post", f"/api/jobs/{pid}/prepare"),
        ("get", f"/api/jobs/{pid}/snapshots"), ("get", "/api/snapshots/1/pdf"),
        ("get", "/api/snapshots.zip"), ("post", f"/api/jobs/{pid}/resume/1/approve"),
        ("put", f"/api/jobs/{pid}/application"),
    ]  # fmt: skip
    for method, path in paths:
        assert getattr(client, method)(path).status_code == 401, path
    ok = client.get(f"/api/jobs/{pid}/prepare", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200


# ---- found by the independent verification ---------------------------------------------------


def reservations(engine, *, open_only=True):
    sql = "SELECT count(*) FROM budget_reservation" + (
        " WHERE released_at IS NULL" if open_only else ""
    )
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def test_marking_applied_works_without_an_injected_clock(db_url, engine, tmp_path):
    """In the real app ApiDeps.today is None; the route must not call it."""
    client = make_client(db_url, engine, tmp_path)
    client.app.state.deps.today = None
    pid = add_posting(engine)
    done = client.put(f"/api/jobs/{pid}/application", json={"status": "applied"})
    assert done.status_code == 200, done.text
    assert done.json()["applied_on"] == "2026-12-13"


def test_edit_goes_through_the_budget_and_is_released(db_url, engine, tmp_path):
    client = make_client(db_url, engine, tmp_path)
    pid = add_posting(engine)
    prepare(client, pid, json={"jd_text": JD_EN})
    rid = client.get(f"/api/jobs/{pid}/prepare").json()["resume_version_id"]
    content = client.get(f"/api/jobs/{pid}/resume/{rid}").json()["content"]
    before = reservations(engine, open_only=False)
    edited = client.post(f"/api/jobs/{pid}/resume/{rid}/edit", json={"content": content})
    assert edited.status_code == 200
    assert reservations(engine, open_only=False) == before + 1  # the edit reserved...
    assert reservations(engine) == 0  # ...and released


def test_edit_over_budget_is_refused_before_any_model_call(db_url, engine, tmp_path):
    from decimal import Decimal

    flow = Flow()
    client = make_client(db_url, engine, tmp_path, flow)
    pid = add_posting(engine)
    prepare(client, pid, json={"jd_text": JD_EN})
    rid = client.get(f"/api/jobs/{pid}/prepare").json()["resume_version_id"]
    content = client.get(f"/api/jobs/{pid}/resume/{rid}").json()["content"]
    client.app.state.deps.llm_settings = client.app.state.deps.llm_settings.model_copy(
        update={"daily_llm_budget_usd": Decimal("0.0001")}
    )
    calls = flow.calls
    refused = client.post(f"/api/jobs/{pid}/resume/{rid}/edit", json={"content": content})
    assert refused.status_code == 402 and refused.json()["error"]["code"] == "over_budget"
    assert flow.calls == calls


def test_the_confirmation_counts_postings_so_more_work_on_a_counted_one_is_not_a_new_run(
    db_url, engine, tmp_path
):
    llm = LLMSettings(
        main_model="claude-sonnet-5-5", judge_model="gpt-5-judge", prepare_confirm_after=1,
        anthropic_api_key="sk-ant-test-key-0123456789", openai_api_key="sk-test-0123456789",
    )  # fmt: skip
    client = make_client(db_url, engine, tmp_path, llm=llm)
    pid, other = add_posting(engine), add_posting(engine, title="Another")
    prepare(client, pid, json={"jd_text": JD_EN})  # posting number 1 today
    rid = client.get(f"/api/jobs/{pid}/prepare").json()["resume_version_id"]
    content = client.get(f"/api/jobs/{pid}/resume/{rid}").json()["content"]

    # an edit and a rewrite of the posting already counted today are not a second run: no gate
    assert (
        client.post(f"/api/jobs/{pid}/resume/{rid}/edit", json={"content": content}).status_code
        == 200
    )
    assert (
        client.post(f"/api/jobs/{pid}/resume/{rid}/rewrite", json={"note": "x"}).status_code == 200
    )
    assert reservations(engine) == 0  # and every reservation was released
    # a different posting is the second one today, so it asks
    gated = prepare(client, other, json={"jd_text": JD_EN})
    assert gated.status_code == 409 and gated.json()["error"]["code"] == "needs_confirmation"
    forecast = client.get(f"/api/jobs/{other}/prepare/estimate").json()
    assert forecast["outcome"] == "needs_confirmation" and forecast["run_number"] == 2
    assert client.get(f"/api/jobs/{pid}/prepare/estimate").json()["outcome"] == "ok"


def test_a_refused_rewrite_of_an_approved_resume_reserves_nothing(client, engine):
    pid = add_posting(engine)
    prepare(client, pid, json={"jd_text": JD_EN})
    rid = client.get(f"/api/jobs/{pid}/prepare").json()["resume_version_id"]
    client.post(f"/api/jobs/{pid}/resume/{rid}/approve")
    before = reservations(engine, open_only=False)
    refused = client.post(f"/api/jobs/{pid}/resume/{rid}/rewrite", json={})
    assert refused.status_code == 409
    assert reservations(engine, open_only=False) == before  # refused before reserving


def test_pasting_a_jd_and_accepting_requirements_are_budgeted_too(db_url, engine, tmp_path):
    from decimal import Decimal

    llm = LLMSettings(
        main_model="claude-sonnet-5-5", judge_model="gpt-5-judge",
        daily_llm_budget_usd=Decimal("0.0001"),
        anthropic_api_key="sk-ant-test-key-0123456789", openai_api_key="sk-test-0123456789",
    )  # fmt: skip
    flow = Flow()
    client = make_client(db_url, engine, tmp_path, flow, llm=llm)
    pid = add_posting(engine)
    assert client.put(f"/api/jobs/{pid}/jd", json={"jd_text": JD_EN}).status_code == 402
    assert client.post(f"/api/jobs/{pid}/accept-requirements").status_code == 402
    assert flow.calls == 0 and reservations(engine) == 0


def test_a_second_paste_cannot_replace_the_jd_of_a_running_run(db_url, engine, tmp_path):
    from jobagent.services import prepare as prepare_service

    client = make_client(db_url, engine, tmp_path)
    pid = add_posting(engine)
    deps = client.app.state.deps
    prepare_service.begin(
        deps.settings, deps.llm_settings, engine, pid, confirm=False, jd_text=JD_EN, now=NOW
    )  # a run is now set up and "running"
    refused = prepare(client, pid, json={"jd_text": "Some completely different job text here."})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "already_running"
    with engine.connect() as conn:
        saved = conn.execute(
            text("SELECT jd_text FROM job_posting WHERE id = :p"), {"p": pid}
        ).scalar_one()
    assert saved.strip() == JD_EN.strip()


def test_an_embedder_failure_leaves_no_run_and_no_reservation(db_url, engine, tmp_path):
    from jobagent.retrieval.embedder import EmbedderError

    client = make_client(db_url, engine, tmp_path)

    def broken():
        raise EmbedderError("down")

    client.app.state.deps.get_embedder = broken
    pid = add_posting(engine)
    assert prepare(client, pid, json={"jd_text": JD_EN}).status_code == 503
    assert reservations(engine, open_only=False) == 0
    assert client.get(f"/api/jobs/{pid}/prepare").json()["state"] == "none"
