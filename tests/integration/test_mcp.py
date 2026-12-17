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
