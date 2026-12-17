"""The MCP server (P8): nine tools over the services, and what the person is told about each.

Real database and Typst; a scripted model. The in-memory client talks to the very server object
``jobagent mcp`` runs; one test starts the real command over stdio to show it opens no port.
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from render_support import FONT_DIR, MISSING
from sqlalchemy import text

from jobagent.llm import PromptLibrary
from jobagent.mcp.server import build_server
from jobagent.mcp.tools import McpDeps
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database
from tests.integration.test_paste_jd import JD_EN
from tests.integration.test_prepare import Flow

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
NOW = datetime(2026, 12, 13, 4, 0, tzinfo=UTC)
PRIVATE_ID = "sal-private-review"
LLM = LLMSettings(main_model="claude-sonnet-5-5", judge_model="claude-haiku-5-5")

NINE = {
    "search_experience", "parse_job", "evaluate_fit", "generate_resume", "approve_resume",
    "log_application", "gap_report", "ingest_job_alerts", "list_daily_jobs",
}  # fmt: skip
READS = {"search_experience", "gap_report", "list_daily_jobs"}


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


def make(db_url, engine, tmp_path, *, demo=False, flow=None, llm=LLM, run_ingest=None):
    profile = tmp_path / "profile.yaml"
    profile.write_text("name: Demo Engineer\ncontact:\n  - demo@example.com\n")
    settings = Settings(
        database_url=db_url, data_dir=tmp_path, profile_file=profile, font_dir=FONT_DIR,
        demo_mode=demo,
    )  # fmt: skip
    deps = McpDeps(
        settings=settings, llm_settings=llm, provider=flow or Flow(),
        library=PromptLibrary(REPO / "prompts"), get_embedder=lambda: FakeEmbedder(),
        engine=engine, run_ingest=run_ingest or (lambda: None), now=lambda: NOW,
    )  # fmt: skip
    return build_server(deps)


def call(server, name, **arguments):
    """The tool's structured answer, or the error text."""

    async def go():
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(go())
    if result.is_error:
        return "ERROR: " + "".join(getattr(c, "text", "") for c in result.content)
    return result.structured_content


def tools_of(server):
    async def go():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    return {t.name: t for t in asyncio.run(go())}


def add_posting(engine, *, title="Backend Engineer", triage="shortlisted", score=None, seen=NOW):
    with engine.begin() as conn:
        pid = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, triage_status, "
                "first_seen_at) VALUES ('manual','Initech',:t,:k,:tr,:s) RETURNING id"
            ),
            {"t": title, "k": f"i|{title}", "tr": triage, "s": seen},
        ).scalar_one()
        if score is not None:
            conn.execute(
                text(
                    "INSERT INTO job_screening (posting_id, score, hard_filter_passed, "
                    "hard_filter_reasons, matched_item_ids, reason, screen_version) "
                    "VALUES (:p,:s,true,'{}','{}','Matches well.','1:0.6')"
                ),
                {"p": pid, "s": score},
            )
    return pid


# ---- the nine tools and what they say about themselves ------------------------------------


def test_the_server_lists_exactly_the_nine_tools(db_url, engine, tmp_path):
    assert set(tools_of(make(db_url, engine, tmp_path))) == NINE


def test_every_tool_has_input_and_output_schemas_and_says_what_it_does(db_url, engine, tmp_path):
    for name, tool in tools_of(make(db_url, engine, tmp_path)).items():
        assert tool.input_schema["type"] == "object", name
        assert tool.output_schema, name
        assert len(tool.description or "") > 40, name


def test_writing_tools_say_which_tables_they_write_and_are_not_marked_read_only(
    db_url, engine, tmp_path
):
    tools = tools_of(make(db_url, engine, tmp_path))
    for name in NINE - READS:
        assert "WRITES:" in tools[name].description, name
        assert tools[name].annotations.read_only_hint is False, name
        assert tools[name].annotations.destructive_hint is False, name
    for name in READS:
        assert tools[name].annotations.read_only_hint is True, name
        assert "WRITES" not in tools[name].description, name
    for name in ("parse_job", "evaluate_fit", "generate_resume"):
        assert "SPENDS model tokens" in tools[name].description, name
    assert "job_posting" in tools["parse_job"].description
    assert "fit_assessment" in tools["evaluate_fit"].description
    assert "resume_version" in tools["generate_resume"].description
    assert "application" in tools["log_application"].description
    assert "job_screening" in tools["ingest_job_alerts"].description


def test_search_experience_returns_the_best_items(db_url, engine, tmp_path):
    out = call(
        make(db_url, engine, tmp_path), "search_experience", query="kafka streaming events", k=3
    )
    assert 1 <= len(out["hits"]) <= 3
    assert any("kafka" in h["tags"] or "Kafka" in h["text"] for h in out["hits"])
    assert {"id", "kind", "text", "tags", "score"} <= set(out["hits"][0])


def test_list_daily_jobs_is_ordered_filtered_and_read_only(db_url, engine, tmp_path):
    add_posting(engine, title="Low", score=40)
    add_posting(engine, title="High", score=90)
    add_posting(engine, title="Old", score=95, seen=datetime(2026, 12, 1, tzinfo=UTC))
    server = make(db_url, engine, tmp_path)
    out = call(server, "list_daily_jobs", days=1)
    assert [j["title"] for j in out["jobs"]] == ["High", "Low"]
    assert out["jobs"][0]["score"] == 90 and out["jobs"][0]["reason"] == "Matches well."
    assert [j["title"] for j in call(server, "list_daily_jobs", min_score=60)["jobs"]] == ["High"]
    assert "Old" in [j["title"] for j in call(server, "list_daily_jobs", days=30)["jobs"]]


def test_gap_report_summarises_the_assessments(db_url, engine, tmp_path):
    pid = add_posting(engine)
    with engine.begin() as conn:
        aid = conn.execute(
            text(
                "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
                "recruiter_summary, career_window, recent_years, total_years, model, "
                "prompt_version, used_private) VALUES (:p, 70, 'apply', 's', 'recent_only', 2, 5, "
                "'m', 'v', false) RETURNING id"
            ),
            {"p": pid},
        ).scalar_one()
        for name, verdict in (("Kubernetes", "gap"), ("Python", "met")):
            rid = conn.execute(
                text(
                    "INSERT INTO job_requirement (posting_id, text, source_span, type, category) "
                    "VALUES (:p, :t, :t, 'hard', 'language') RETURNING id"
                ),
                {"p": pid, "t": name},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO requirement_match (assessment_id, requirement_id, verdict, "
                    "evidence_item_ids, reason) VALUES (:a, :r, :v, :e, 'r')"
                ),
                {"a": aid, "r": rid, "v": verdict, "e": ["x-y"] if verdict != "gap" else []},
            )
    out = call(make(db_url, engine, tmp_path), "gap_report")
    assert out["assessed_postings"] == 1 and out["verdicts"] == {"met": 1, "partial": 0, "gap": 1}
    assert out["top_gaps"][0]["requirement"] == "Kubernetes"


@pytest.mark.skipif(MISSING, reason="typst or the Noto Sans TC fonts are not installed")
def test_parse_evaluate_generate_approve_and_log_run_end_to_end(db_url, engine, tmp_path):
    server = make(db_url, engine, tmp_path, demo=True)

    parsed = call(server, "parse_job", jd_text=JD_EN, company="Initech", title="Backend Engineer")
    assert parsed["created"] is True and parsed["parse_status"] == "parsed"
    assert parsed["requirements"]
    pid = parsed["posting_id"]
    again = call(server, "parse_job", jd_text=JD_EN, company="Initech", title="Backend Engineer")
    assert again["posting_id"] == pid and again["created"] is False

    fit = call(server, "evaluate_fit", posting_id=pid)
    assert fit["overall_score"] is not None and fit["matches"]
    assert {m["verdict"] for m in fit["matches"]} <= {"met", "partial", "gap"}

    draft = call(server, "generate_resume", posting_id=pid)
    assert not isinstance(draft, str), draft
    assert draft["status"] == "awaiting_approval" and draft["can_approve"], draft
    assert draft["pages"] == 1 and draft["bullets"]
    assert all(b["source_item_ids"] for b in draft["bullets"])  # every line cites its sources

    approved = call(server, "approve_resume", resume_id=draft["resume_id"])
    assert approved["status"] == "approved" and approved["pdf_sha256"]
    assert call(server, "approve_resume", resume_id=draft["resume_id"]).startswith("ERROR")

    logged = call(server, "log_application", posting_id=pid, status="applied", note="via MCP")
    assert logged["status"] == "applied" and logged["resume_version_id"] == approved["snapshot_id"]
    assert logged["note"] == "via MCP"


def test_ingest_job_alerts_reports_the_counts(db_url, engine, tmp_path):
    result = SimpleNamespace(
        ingest=SimpleNamespace(status="success", emails_processed=4, new_jobs=3, duplicate_jobs=1),
        screening=SimpleNamespace(screened=3),
        screening_error=None,
    )
    out = call(make(db_url, engine, tmp_path, run_ingest=lambda: result), "ingest_job_alerts")
    assert out == {
        "status": "success", "emails_processed": 4, "new_jobs": 3, "duplicate_jobs": 1,
        "screened": 3, "screening_note": None,
    }  # fmt: skip


# ---- money, privacy and what an error may say ---------------------------------------------


def test_a_tool_that_spends_asks_for_confirmation_with_the_estimate(db_url, engine, tmp_path):
    llm = LLM.model_copy(update={"prepare_confirm_after": 1})
    server = make(db_url, engine, tmp_path, llm=llm)
    first = call(server, "parse_job", jd_text=JD_EN, company="A", title="One")
    assert first["parse_status"] == "parsed"
    gated = call(server, "parse_job", jd_text=JD_EN, company="B", title="Two")
    assert (
        gated.startswith("ERROR") and "confirm=true" in gated and "Estimated cost up to $" in gated
    )
    assert (
        call(server, "parse_job", jd_text=JD_EN, company="B", title="Two", confirm=True)[
            "parse_status"
        ]
        == "parsed"
    )


def test_over_budget_is_refused_without_calling_the_model(db_url, engine, tmp_path):
    flow = Flow()
    tiny = LLM.model_copy(update={"daily_llm_budget_usd": Decimal("0.0001")})
    out = call(make(db_url, engine, tmp_path, flow=flow, llm=tiny), "parse_job",
               jd_text=JD_EN, company="A", title="One")  # fmt: skip
    assert out.startswith("ERROR") and "budget" in out and flow.calls == 0


def test_an_unknown_posting_is_a_clear_error_not_a_crash(db_url, engine, tmp_path):
    server = make(db_url, engine, tmp_path)
    for name, args in (
        ("evaluate_fit", {"posting_id": 999999}),
        ("generate_resume", {"posting_id": 999999}),
        ("approve_resume", {"resume_id": 999999}),
        ("log_application", {"posting_id": 999999, "status": "applied"}),
        ("parse_job", {"jd_text": "x", "posting_id": 999999}),
    ):
        assert call(server, name, **args).startswith("ERROR"), name


def test_an_error_never_carries_a_key_a_path_or_a_host(db_url, engine, tmp_path):
    secret = "sk-ant-api03-SECRETSECRETSECRET"

    def boom():
        raise RuntimeError(
            f"cannot read /Users/someone/data/gmail_token.json with {secret} at db.internal:5432"
        )

    out = call(make(db_url, engine, tmp_path, run_ingest=boom), "ingest_job_alerts")
    assert out.endswith("unexpected error (RuntimeError)")
    for leak in (secret, "/Users", "gmail_token", "db.internal"):
        assert leak not in out


def test_demo_mode_never_returns_a_private_item_from_any_tool(db_url, engine, tmp_path):
    """P8-5 (the third exit of P0a-7): the private item is in the database and in no answer."""
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT visibility FROM experience_item WHERE id = :i"), {"i": PRIVATE_ID}
            ).scalar_one()
            == "private"
        )
    demo = make(db_url, engine, tmp_path, demo=True)
    pid = add_posting(engine, score=70)
    answers = [
        call(demo, "search_experience", query="private code review", k=20),
        call(demo, "search_experience", query="sal-private-review mentoring review", k=20),
        call(demo, "gap_report"),
        call(demo, "list_daily_jobs", days=30),
        call(demo, "parse_job", jd_text=JD_EN, posting_id=pid),
        call(demo, "evaluate_fit", posting_id=pid),
    ]
    assert PRIVATE_ID not in json.dumps(answers)
    # and with demo mode off the same search can see it, so the test is not passing by accident
    normal = call(
        make(db_url, engine, tmp_path), "search_experience", query="private code review", k=20
    )
    assert PRIVATE_ID in json.dumps(normal)


# ---- stdio only ---------------------------------------------------------------------------


def test_the_real_command_serves_over_stdio_and_opens_no_network_port(db_url, tmp_path):
    env = {
        "JOBAGENT_DATABASE_URL": db_url, "JOBAGENT_DEMO_MODE": "true",
        "JOBAGENT_DATA_DIR": str(tmp_path), "JOBAGENT_EMBEDDER_URL": "http://127.0.0.1:9",
        "PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
    }  # fmt: skip
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from jobagent.cli.main import app; app()", "mcp"],
        env=env,
    )

    async def go():
        async with Client(params) as client:
            listed = {t.name for t in (await client.list_tools()).tools}
            report = await client.call_tool("gap_report", {})
            children = psutil.Process().children(recursive=True)
            servers = [p for p in children if "mcp" in " ".join(p.cmdline())]
            sockets = [
                c for p in servers for c in p.net_connections(kind="inet")
            ]  # listening or connected to another host
            return listed, report, servers, sockets

    listed, report, servers, sockets = asyncio.run(go())
    assert listed == NINE and not report.is_error  # it works over stdio...
    assert servers, "the server process was not found"
    assert not [c for c in sockets if c.status == psutil.CONN_LISTEN]  # ...and listens nowhere
    # the only connections it makes are the outgoing ones to the database
    assert all(c.raddr and c.raddr.port == make_url_port(db_url) for c in sockets)


def make_url_port(url: str) -> int:
    from sqlalchemy.engine import make_url

    return int(make_url(url).port)


# ---- found by the independent verification ------------------------------------------------


def count(engine, table):
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def posting_row(engine, pid):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT triage_status, jd_text FROM job_posting WHERE id = :i"), {"i": pid}
        ).one()


def test_parse_job_never_replaces_a_different_job_description_without_being_told(
    db_url, engine, tmp_path
):
    server = make(db_url, engine, tmp_path, demo=True)
    first = call(server, "parse_job", jd_text=JD_EN, company="Initech", title="Dup Role")
    pid = first["posting_id"]
    other = "A completely different job description for another role entirely."
    refused = call(server, "parse_job", jd_text=other, company="initech inc", title="Dup Role")
    assert refused.startswith("ERROR") and "replace_jd=true" in refused
    assert posting_row(engine, pid).jd_text.strip() == JD_EN.strip()  # untouched
    replaced = call(
        server, "parse_job", jd_text=other, company="Initech", title="Dup Role", replace_jd=True
    )
    assert replaced["posting_id"] == pid
    assert posting_row(engine, pid).jd_text.strip() == other


def test_parse_job_follows_the_web_flows_candidate_rule(db_url, engine, tmp_path):
    server = make(db_url, engine, tmp_path, demo=True)
    dismissed = add_posting(engine, title="Dismissed", triage="dismissed")
    assert call(server, "parse_job", jd_text=JD_EN, posting_id=dismissed).startswith("ERROR")
    assert posting_row(engine, dismissed).jd_text is None  # nothing was written
    fresh = add_posting(engine, title="Fresh", triage="new")
    assert call(server, "parse_job", jd_text=JD_EN, posting_id=fresh)["parse_status"] == "parsed"
    assert posting_row(engine, fresh).triage_status == "shortlisted"  # choosing it makes it one


def test_a_refused_parse_job_leaves_no_empty_posting_behind(db_url, engine, tmp_path):
    llm = LLM.model_copy(update={"prepare_confirm_after": 0})  # every new posting needs a yes
    server = make(db_url, engine, tmp_path, llm=llm)
    before = count(engine, "job_posting")
    for n in range(3):
        refused = call(server, "parse_job", jd_text=JD_EN, company=f"Ghost {n}", title="Role")
        assert refused.startswith("ERROR") and "confirm=true" in refused
    assert count(engine, "job_posting") == before
    assert count(engine, "budget_reservation") == 0


def test_steps_that_cannot_run_are_refused_before_any_money_is_set_aside(db_url, engine, tmp_path):
    flow = Flow()
    server = make(db_url, engine, tmp_path, flow=flow)
    not_candidate = add_posting(engine, title="New one", triage="new")
    unparsed = add_posting(engine, title="Unparsed", triage="shortlisted")
    for name, pid in (("evaluate_fit", not_candidate), ("generate_resume", not_candidate),
                      ("evaluate_fit", unparsed), ("generate_resume", unparsed)):  # fmt: skip
        assert call(server, name, posting_id=pid).startswith("ERROR"), (name, pid)
    assert count(engine, "budget_reservation") == 0 and flow.calls == 0


def test_evaluate_fit_goes_through_the_budget_and_does_not_call_the_model_when_refused(
    db_url, engine, tmp_path
):
    flow = Flow()
    tiny = LLM.model_copy(update={"daily_llm_budget_usd": Decimal("0.0001")})
    server = make(db_url, engine, tmp_path, flow=flow)
    pid = call(server, "parse_job", jd_text=JD_EN, company="Initech", title="Budgeted")[
        "posting_id"
    ]
    calls_before = flow.calls
    poor = make(db_url, engine, tmp_path, flow=flow, llm=tiny)
    refused = call(poor, "evaluate_fit", posting_id=pid)
    assert refused.startswith("ERROR") and "budget" in refused and flow.calls == calls_before


def test_generate_resume_runs_under_the_reserved_spend_limit(db_url, engine, tmp_path, monkeypatch):
    from jobagent.services import resume as resume_service

    pid = add_posting(engine, title="Limited")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
                "recruiter_summary, career_window, recent_years, total_years, model, "
                "prompt_version, used_private) VALUES (:p, 70, 'apply', 's', 'recent_only', 2, 5, "
                "'m', 'v', false)"
            ),
            {"p": pid},
        )
    seen = {}

    def spy(*args, **kwargs):
        seen.update(kwargs)
        raise resume_service.ResumeError("stopped for the test")

    monkeypatch.setattr(resume_service, "generate_resume", spy)
    out = call(make(db_url, engine, tmp_path), "generate_resume", posting_id=pid)
    assert "stopped for the test" in out
    assert seen["spend_limit"] is not None and seen["spend_limit"] > 0
    with engine.connect() as conn:  # and the reservation was given back
        assert (
            conn.execute(
                text("SELECT count(*) FROM budget_reservation WHERE released_at IS NULL")
            ).scalar_one()
            == 0
        )


def test_approving_a_draft_that_cannot_be_approved_is_an_error_not_a_success(
    db_url, engine, tmp_path, monkeypatch
):
    from jobagent.core.resume import ResumeContent
    from jobagent.services import resume as resume_service

    blocked = resume_service.ResumeRun(
        resume_id=1, posting_id=1, status="awaiting_approval", content=None,
        findings=({"validator": "numbers_grounded", "bullet_index": 0, "level": "block",
                   "message": "the number 99 is not in the sources"},),
        layout=None, can_approve=False, failure=None,
        notice="this version cannot be approved yet: numbers_grounded", cost_usd=Decimal("0"),
    )  # fmt: skip
    assert ResumeContent  # (the type the run would carry)
    monkeypatch.setattr(resume_service, "act_on_resume", lambda *a, **k: blocked)
    out = call(make(db_url, engine, tmp_path), "approve_resume", resume_id=1)
    assert out.startswith("ERROR") and "cannot be approved yet" in out


def test_only_one_import_runs_at_a_time_and_an_exhausted_day_stops_it(db_url, engine, tmp_path):
    import threading
    import time

    started, release = threading.Event(), threading.Event()
    results = []

    def slow():
        started.set()
        release.wait(5)
        return SimpleNamespace(
            ingest=SimpleNamespace(
                status="success", emails_processed=0, new_jobs=0, duplicate_jobs=0
            ),
            screening=None, screening_error=None,
        )  # fmt: skip

    server = make(db_url, engine, tmp_path, run_ingest=slow)
    worker = threading.Thread(target=lambda: results.append(call(server, "ingest_job_alerts")))
    worker.start()
    assert started.wait(5)
    second = call(server, "ingest_job_alerts")
    release.set()
    worker.join(5)
    assert second.startswith("ERROR") and "already running" in second
    assert results and results[0]["status"] == "success"
    time.sleep(0)

    with engine.begin() as conn:  # today's money is all spent
        conn.execute(
            text(
                "INSERT INTO llm_call (at, purpose, model, input_tokens, output_tokens, cost_usd, "
                "status) VALUES (:at, 'x', 'm', 1, 1, 99, 'ok')"
            ),
            {"at": NOW},
        )
    ran = []
    broke = call(
        make(db_url, engine, tmp_path, run_ingest=lambda: ran.append(1)), "ingest_job_alerts"
    )
    assert broke.startswith("ERROR") and "budget" in broke and ran == []


def test_a_failed_import_says_why_in_safe_words(db_url, engine, tmp_path):
    from jobagent.services.daily import SAFE_ERRORS

    safe_error = SAFE_ERRORS[0]("the Gmail token was revoked; run `jobagent gmail auth` again")

    def fail():
        raise safe_error

    out = call(make(db_url, engine, tmp_path, run_ingest=fail), "ingest_job_alerts")
    assert out.endswith(
        "the import failed: the Gmail token was revoked; run `jobagent gmail auth` again"
    )


def test_a_value_the_database_refuses_is_not_called_a_database_outage(db_url, engine, tmp_path):
    server = make(db_url, engine, tmp_path)
    for name, args in (
        ("approve_resume", {"resume_id": 2**70}),
        ("parse_job", {"jd_text": JD_EN, "company": "Nul\x00l", "title": "Role"}),
    ):
        out = call(server, name, **args)
        assert out.startswith("ERROR") and "not available" not in out, (name, out)


def test_every_description_lists_what_the_tool_really_writes(db_url, engine, tmp_path):
    tools = tools_of(make(db_url, engine, tmp_path))
    for name in ("parse_job", "evaluate_fit", "generate_resume"):
        assert "budget_reservation" in tools[name].description, name
        assert "llm_call" in tools[name].description, name
    assert "job_requirement" in tools["parse_job"].description
    assert "replace_jd" in tools["parse_job"].description
    assert "requirement_match" in tools["evaluate_fit"].description
    assert "checkpoint" in tools["generate_resume"].description
    assert "IRREVERSIBLE" in tools["approve_resume"].description
    assert "snapshots folder" in tools["approve_resume"].description
    assert "llm_call" in tools["ingest_job_alerts"].description
    assert "clears the date" in tools["log_application"].description


def test_annotations_say_which_tools_may_be_repeated_and_which_reach_outside(
    db_url, engine, tmp_path
):
    tools = tools_of(make(db_url, engine, tmp_path))
    assert tools["log_application"].annotations.idempotent_hint is True
    for name in NINE - {"log_application"} - READS:
        assert tools[name].annotations.idempotent_hint is False, name
    for name in READS:
        assert tools[name].annotations.open_world_hint is False, name
    for name in ("parse_job", "evaluate_fit", "generate_resume", "ingest_job_alerts"):
        assert tools[name].annotations.open_world_hint is True, name


def test_the_three_read_tools_write_nothing_at_all(db_url, engine, tmp_path):
    add_posting(engine, title="Shown", score=80)
    tables = ("job_posting", "job_screening", "llm_call", "budget_reservation", "fit_assessment",
              "resume_version", "application", "ingest_run", "experience_item")  # fmt: skip
    server = make(db_url, engine, tmp_path)
    before = {t: count(engine, t) for t in tables}
    call(server, "search_experience", query="python api", k=5)
    call(server, "list_daily_jobs", days=30, include_filtered=True)
    call(server, "gap_report")
    assert {t: count(engine, t) for t in tables} == before


def test_list_daily_jobs_hides_the_filtered_ones_unless_asked(db_url, engine, tmp_path):
    shown = add_posting(engine, title="Passes", score=70)
    hidden = add_posting(engine, title="Filtered", score=95)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE job_screening SET hard_filter_passed = false WHERE posting_id = :p"),
            {"p": hidden},
        )
    server = make(db_url, engine, tmp_path)
    plain = call(server, "list_daily_jobs", days=30)
    assert [j["id"] for j in plain["jobs"]] == [shown] and plain["hidden_by_filters"] == 1
    everything = call(server, "list_daily_jobs", days=30, include_filtered=True)
    assert {j["id"] for j in everything["jobs"]} == {shown, hidden}


def test_manual_postings_are_created_once_even_when_asked_at_the_same_time(db_url, engine):
    from concurrent.futures import ThreadPoolExecutor

    from jobagent.services import jobs

    with ThreadPoolExecutor(8) as pool:
        results = list(
            pool.map(
                lambda _: jobs.create_manual_posting(engine, company="Racer", title="Role"),
                range(8),
            )
        )
    assert len({pid for pid, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT triage_status, source FROM job_posting WHERE id = :i"),
            {"i": results[0][0]},
        ).one()
    assert tuple(row) == ("shortlisted", "manual")


def test_the_gap_report_uses_the_newest_assessment_and_respects_private_use(
    db_url, engine, tmp_path
):
    pid = add_posting(engine, title="Assessed")

    def assessment(used_private, verdicts):
        with engine.begin() as conn:
            aid = conn.execute(
                text(
                    "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
                    "recruiter_summary, career_window, recent_years, total_years, model, "
                    "prompt_version, used_private) VALUES (:p, 70, 'apply', 's', 'recent_only', "
                    "2, 5, 'm', 'v', :u) RETURNING id"
                ),
                {"p": pid, "u": used_private},
            ).scalar_one()
            for req, verdict in verdicts.items():
                rid = conn.execute(
                    text(
                        "INSERT INTO job_requirement "
                        "(posting_id, text, source_span, type, category) "
                        "VALUES (:p, :t, :t, 'hard', 'language') RETURNING id"
                    ),
                    {"p": pid, "t": req},
                ).scalar_one()
                conn.execute(
                    text(
                        "INSERT INTO requirement_match (assessment_id, requirement_id, verdict, "
                        "evidence_item_ids, reason) VALUES (:a, :r, :v, :e, 'r')"
                    ),
                    {"a": aid, "r": rid, "v": verdict, "e": [] if verdict == "gap" else ["x-y"]},
                )

    assessment(False, {"OldGap": "gap"})  # an older assessment: it must not count
    assessment(False, {"NewGap": "gap", "Fine": "met"})
    normal = call(make(db_url, engine, tmp_path), "gap_report")
    assert [g["requirement"] for g in normal["top_gaps"]] == ["NewGap"]
    assert normal["verdicts"] == {"met": 1, "partial": 0, "gap": 1}

    assessment(True, {"PrivateGap": "gap"})  # the newest one was made with private items in view
    demo = call(make(db_url, engine, tmp_path, demo=True), "gap_report")
    assert demo["assessed_postings"] == 0 and demo["top_gaps"] == []  # left out entirely
    assert "PrivateGap" not in json.dumps(demo)
    seen = call(make(db_url, engine, tmp_path), "gap_report")
    assert [g["requirement"] for g in seen["top_gaps"]] == ["PrivateGap"]


def test_the_command_fails_with_a_short_message_and_no_password(tmp_path):
    import subprocess

    def start(**env):
        base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "JOBAGENT_DEMO_MODE": "true"}
        return subprocess.run(
            [sys.executable, "-c", "from jobagent.cli.main import app; app()", "mcp"],
            input="", capture_output=True, text=True, timeout=60, env={**base, **env},
        )  # fmt: skip

    down = start(JOBAGENT_DATABASE_URL="postgresql://someone:SECRETPW@127.0.0.1:1/x")
    bad = start(
        JOBAGENT_DATABASE_URL="postgresql://u:pw@127.0.0.1:5432/x",
        JOBAGENT_GMAIL_NEWER_THAN_DAYS="99",
    )
    for run in (down, bad):
        assert run.returncode == 1 and run.stdout == ""
        assert run.stderr.startswith("Error:") and "Traceback" not in run.stderr
        assert "SECRETPW" not in run.stderr
