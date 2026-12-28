# ruff: noqa: E501  (long assertions and section rules read best on one line)
"""The REST API end to end: real FastAPI app, real services, a real database."""

import threading
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from jobagent.agents.parse import MAX_JD_CHARS
from jobagent.api.app import ApiDeps, ApiError, create_app
from jobagent.llm import LLMRefusalError, PromptLibrary
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.settings import GmailSettings, LLMSettings, Settings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database
from tests.integration.test_paste_jd import BAD, GOOD, JD_EN, Pipeline, R, answer

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
NOW = datetime(2026, 10, 14, 6, 40, tzinfo=UTC)
TODAY = date(2026, 10, 14)
TOKEN = "tok-0123456789abcdef0123"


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
        conn.execute(text("ALTER TABLE resume_version DISABLE TRIGGER USER"))
        conn.execute(text("TRUNCATE ingest_run CASCADE"))
        conn.execute(text("TRUNCATE job_posting, alert_email CASCADE"))
        conn.execute(text("ALTER TABLE resume_version ENABLE TRIGGER USER"))
        conn.execute(text("DELETE FROM job_preference"))
    engine.dispose()


class Started:
    def __init__(self) -> None:
        self.count = 0
        self.error: ApiError | None = None

    def __call__(self) -> None:
        if self.error:
            raise self.error
        self.count += 1


def make_client(db_url, engine, provider=None, *, started=None, get_embedder=None, **settings_kw):
    started = started or Started()
    settings = Settings(database_url=db_url, **settings_kw)
    deps = ApiDeps(
        settings=settings,
        llm_settings=LLMSettings(),
        provider=provider or Pipeline(answer(*GOOD)),
        library=PromptLibrary(REPO / "prompts"),
        get_embedder=get_embedder or (lambda: FakeEmbedder()),
        engine=engine,
        start_ingest=started,
        now=lambda: NOW,
        today=lambda: TODAY,
    )
    client = TestClient(create_app(deps), raise_server_exceptions=False)
    client.started = started
    return client


@pytest.fixture
def client(db_url, engine):
    return make_client(db_url, engine)


def add_posting(engine, title, *, seen=NOW - timedelta(hours=2), triage="new", score=None,
                passed=True, reasons=(), matched=(), company="Acme", reason="Matches.") -> int:  # fmt: skip
    with engine.begin() as conn:
        posting_id = conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, url, location, dedupe_key, "
                "triage_status, first_seen_at) VALUES ('linkedin', :c, :t, 'https://x.example/1', "
                "'Taipei', :k, :tr, :seen) RETURNING id"
            ),
            {"c": company, "t": title, "k": f"{company}|{title}", "tr": triage, "seen": seen},
        ).scalar_one()
        if score is not None:
            conn.execute(
                text(
                    "INSERT INTO job_screening (posting_id, score, hard_filter_passed, "
                    "hard_filter_reasons, matched_item_ids, reason, screen_version) "
                    "VALUES (:p, :s, :ok, :r, :m, :why, '1:0.6')"
                ),
                {"p": posting_id, "s": score, "ok": passed, "r": list(reasons),
                 "m": list(matched), "why": reason},
            )  # fmt: skip
    return posting_id


def scalar(engine, sql, **params):
    """One value; the connection is closed (a leaked one would hold a lock the teardown's
    TRUNCATE waits for)."""
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def titles(response):
    return [j["title"] for j in response.json()["jobs"]]


# --- health and the error shape ----------------------------------------------------------------


def test_healthz(client):
    assert client.get("/api/healthz").json() == {"status": "ok"}


def test_unknown_paths_and_methods_use_the_error_shape(client):
    missing = client.get("/api/nope")
    wrong = client.delete("/api/jobs")

    assert missing.status_code == 404 and missing.json()["error"]["code"] == "http_error"
    assert wrong.status_code == 405 and "error" in wrong.json()


def test_validation_errors_say_where_but_never_echo_the_input(client, engine):
    posting_id = add_posting(engine, "Backend Engineer")

    response = client.patch(f"/api/jobs/{posting_id}", json={"triage_status": 12345, "x": "SECRET"})

    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "validation_error"
    assert "SECRET" not in response.text and "12345" not in response.text
    assert all(set(d) == {"loc", "msg"} for d in body["details"])


def test_an_unexpected_error_is_generic(db_url, engine, monkeypatch):
    client = make_client(db_url, engine)
    from jobagent.services import jobs

    def boom(*args, **kwargs):
        raise RuntimeError("SECRET connection string postgresql://u:pw@h/db")

    monkeypatch.setattr(jobs, "list_jobs", boom)

    response = client.get("/api/jobs")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "something went wrong"}
    }
    assert "SECRET" not in response.text


def test_a_database_that_is_down_is_a_503_without_details(db_url):
    dead = make_engine(db_url.rsplit(":", 1)[0] + ":1/nope")  # nothing listens on port 1
    client = make_client(db_url, dead)

    response = client.get("/api/jobs")

    assert (
        response.status_code == 503 and response.json()["error"]["code"] == "database_unavailable"
    )
    assert "nope" not in response.text and "pw" not in response.text


# --- the daily list ------------------------------------------------------------------------------


def test_the_list_is_the_last_24_hours_best_score_first_unscreened_last(client, engine):
    add_posting(engine, "Mid", score=60)
    add_posting(engine, "Best", score=90)
    add_posting(engine, "Unscreened")
    add_posting(engine, "Low", score=10)
    add_posting(engine, "Yesterday+", seen=NOW - timedelta(hours=30), score=99)

    response = client.get("/api/jobs")

    assert response.status_code == 200
    assert titles(response) == ["Best", "Mid", "Low", "Unscreened"]
    assert response.json()["count"] == 4


def test_ties_go_to_the_newest_first(client, engine):
    add_posting(engine, "Older", seen=NOW - timedelta(hours=5), score=50)
    add_posting(engine, "Newer", seen=NOW - timedelta(hours=1), score=50)

    assert titles(client.get("/api/jobs")) == ["Newer", "Older"]


def test_seven_days_widens_the_window(client, engine):
    add_posting(engine, "Today", score=50)
    add_posting(engine, "Last week", seen=NOW - timedelta(days=6), score=70)
    add_posting(engine, "Too old", seen=NOW - timedelta(days=8), score=99)

    assert titles(client.get("/api/jobs?days=7")) == ["Last week", "Today"]
    assert titles(client.get("/api/jobs?days=1")) == ["Today"]


@pytest.mark.parametrize(
    "query",
    ["days=0", "days=31", "days=abc", "min_score=101", "min_score=-1", "limit=0", "limit=501"],
)
def test_bad_query_values_are_rejected(client, query):
    response = client.get(f"/api/jobs?{query}")

    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_min_score(client, engine):
    add_posting(engine, "A", score=80)
    add_posting(engine, "B", score=40)
    add_posting(engine, "Unscreened")

    assert titles(client.get("/api/jobs?min_score=50")) == ["A"]
    assert titles(client.get("/api/jobs?min_score=0")) == ["A", "B"]


def test_filtered_postings_are_hidden_but_counted_and_can_be_shown(client, engine):
    add_posting(engine, "Fine", score=70)
    add_posting(
        engine,
        "Excluded",
        score=80,
        passed=False,
        reasons=["mentions the excluded keyword 'intern'"],
    )

    hidden = client.get("/api/jobs").json()
    shown = client.get("/api/jobs?include_filtered=true").json()

    assert [j["title"] for j in hidden["jobs"]] == ["Fine"] and hidden["filtered_out"] == 1
    assert [j["title"] for j in shown["jobs"]] == ["Excluded", "Fine"] and shown[
        "filtered_out"
    ] == 0
    excluded = shown["jobs"][0]["screening"]
    assert excluded["hard_filter_passed"] is False
    assert excluded["hard_filter_reasons"] == ["mentions the excluded keyword 'intern'"]


def test_dismissed_postings_are_hidden_unless_asked_for(client, engine):
    add_posting(engine, "Kept", score=50)
    add_posting(engine, "Dismissed", score=90, triage="dismissed")

    assert titles(client.get("/api/jobs")) == ["Kept"]
    assert titles(client.get("/api/jobs?include_dismissed=true")) == ["Dismissed", "Kept"]


def test_each_row_has_what_the_list_shows(client, engine):
    add_posting(engine, "Backend Engineer", score=77, matched=["skill-python", "dfc-celery-queue"])

    (job,) = client.get("/api/jobs").json()["jobs"]

    assert {"id", "title", "company", "location", "salary_text", "source", "url", "triage_status",
            "first_seen_at", "seen_count", "jd_status", "jd_parse_status", "screening"} <= set(job)  # fmt: skip
    assert (
        job["company"] == "Acme"
        and job["source"] == "linkedin"
        and job["jd_status"] == "snippet_only"
    )
    screening = job["screening"]
    assert screening["score"] == 77 and screening["reason"] == "Matches."
    assert [i["id"] for i in screening["matched_items"]] == ["skill-python", "dfc-celery-queue"]
    assert screening["matched_items"][0]["tags"]


def test_matched_items_that_no_longer_exist_or_are_private_in_demo_mode_are_left_out(
    db_url, engine
):
    private = "sal-private-review"
    add_posting(engine, "Backend", score=50, matched=["skill-python", private, "gone-item"])

    local = make_client(db_url, engine).get("/api/jobs").json()["jobs"][0]["screening"]
    demo = (
        make_client(db_url, engine, demo_mode=True).get("/api/jobs").json()["jobs"][0]["screening"]
    )

    assert [i["id"] for i in local["matched_items"]] == ["skill-python", private]
    assert [i["id"] for i in demo["matched_items"]] == ["skill-python"]


def _insert_assessment(engine, posting_id: int, *, used_private: bool, marker: str) -> None:
    with engine.begin() as conn:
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
                "prompt_version, used_private) VALUES (:p, 70, 'apply', :m, 'recent_only', "
                "2, 5, 'm', 'p', :u) RETURNING id"
            ),
            {"p": posting_id, "m": marker, "u": used_private},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO requirement_match (assessment_id, requirement_id, verdict, "
                "evidence_item_ids, reason) VALUES (:a, :r, 'met', :e, :m)"
            ),
            {"a": assessment_id, "r": requirement_id, "e": ["skill-python"], "m": marker},
        )


def test_demo_mode_hides_an_assessment_that_was_made_with_private_items_in_view(db_url, engine):
    """Its score, years and wording can carry what the private items said, so it is left out
    whole; the response says so instead of pretending there was none."""
    posting_id = add_posting(engine, "Backend", score=50)
    _insert_assessment(engine, posting_id, used_private=True, marker="MADE-WITH-PRIVATE")

    local = make_client(db_url, engine).get(f"/api/jobs/{posting_id}").json()
    demo_response = make_client(db_url, engine, demo_mode=True).get(f"/api/jobs/{posting_id}")
    demo = demo_response.json()

    assert local["assessment"]["recruiter_summary"] == "MADE-WITH-PRIVATE"
    assert local["assessment_withheld"] is False
    assert demo["assessment"] is None and demo["assessment_withheld"] is True
    assert "MADE-WITH-PRIVATE" not in demo_response.text


def test_demo_mode_shows_an_assessment_that_was_made_without_private_items(db_url, engine):
    posting_id = add_posting(engine, "Backend", score=50)
    _insert_assessment(engine, posting_id, used_private=False, marker="PUBLIC-ONLY")

    demo = make_client(db_url, engine, demo_mode=True).get(f"/api/jobs/{posting_id}").json()

    assert demo["assessment"]["recruiter_summary"] == "PUBLIC-ONLY"
    assert demo["assessment_withheld"] is False


def test_demo_mode_withholds_when_the_newest_assessment_used_private_items(db_url, engine):
    """The newest assessment is the one shown; an older public-made one is not dug up, because it
    would be stale against the current requirements. Demo mode says one is withheld."""
    posting_id = add_posting(engine, "Backend", score=50)
    _insert_assessment(engine, posting_id, used_private=False, marker="OLDER-PUBLIC")
    _insert_assessment(engine, posting_id, used_private=True, marker="NEWER-PRIVATE")

    demo_response = make_client(db_url, engine, demo_mode=True).get(f"/api/jobs/{posting_id}")

    assert demo_response.json()["assessment"] is None
    assert demo_response.json()["assessment_withheld"] is True
    assert "OLDER-PUBLIC" not in demo_response.text and "NEWER-PRIVATE" not in demo_response.text


def test_every_endpoint_that_returns_a_job_hides_private_matches_in_demo_mode(db_url, engine):
    """The triage, paste-JD and accept-requirements responses carry the job too; each handler
    passes the demo flag on separately, so each is checked."""
    private = "sal-private-review"
    demo = make_client(db_url, engine, Pipeline(answer(GOOD[1], BAD)), demo_mode=True)
    local = make_client(db_url, engine, Pipeline(answer(GOOD[1], BAD)))

    def posting() -> int:
        return add_posting(
            engine, "Backend", triage="shortlisted", score=60, matched=["skill-python", private]
        )

    # triage (PATCH)
    shown = local.patch(f"/api/jobs/{posting()}", json={"triage_status": "seen"})
    hidden = demo.patch(f"/api/jobs/{posting()}", json={"triage_status": "seen"})
    assert private in shown.text and private not in hidden.text

    # paste a JD (PUT) then accept the requirements (POST), on the same posting
    posting_id = posting()
    pasted = demo.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})
    accepted = demo.post(f"/api/jobs/{posting_id}/accept-requirements")
    assert pasted.status_code == 200 and accepted.status_code == 200
    assert private not in pasted.text and private not in accepted.text


def test_the_list_carries_no_apply_or_skip_recommendation(client, engine):
    add_posting(engine, "Backend", score=77)

    schemas = client.app.openapi()["components"]["schemas"]

    for name in ("JobListOut", "JobOut", "ScreeningOut", "MatchedItemOut"):
        assert not any(
            "recommend" in p or "apply" in p or "skip" in p for p in schemas[name]["properties"]
        ), name
    text_ = client.get("/api/jobs").text.lower()
    assert "recommend" not in text_ and '"apply' not in text_ and '"skip' not in text_


# --- triage ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["seen", "shortlisted", "dismissed", "new"])
def test_triage_changes_are_stored_and_returned(client, engine, status):
    posting_id = add_posting(engine, "Backend", score=50)

    response = client.patch(f"/api/jobs/{posting_id}", json={"triage_status": status})

    assert response.status_code == 200 and response.json()["triage_status"] == status
    stored = scalar(engine, "SELECT triage_status FROM job_posting WHERE id = :i", i=posting_id)
    assert stored == status


@pytest.mark.parametrize("status", ["apply", "skip", "", "SEEN", "done"])
def test_unknown_triage_values_are_refused(client, engine, status):
    posting_id = add_posting(engine, "Backend")

    response = client.patch(f"/api/jobs/{posting_id}", json={"triage_status": status})

    assert (
        response.status_code == 422 and response.json()["error"]["code"] == "invalid_triage_status"
    )


def test_triage_of_an_unknown_posting(client):
    response = client.patch("/api/jobs/999999", json={"triage_status": "seen"})

    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_extra_fields_in_a_triage_request_are_refused(client, engine):
    posting_id = add_posting(engine, "Backend")

    assert (
        client.patch(
            f"/api/jobs/{posting_id}", json={"triage_status": "seen", "score": 1}
        ).status_code
        == 422
    )


def test_dismissing_removes_the_posting_from_the_default_list(client, engine):
    posting_id = add_posting(engine, "Backend", score=50)
    client.patch(f"/api/jobs/{posting_id}", json={"triage_status": "dismissed"})

    assert titles(client.get("/api/jobs")) == []


# --- pasting a full job description ----------------------------------------------------------------


def shortlisted(client, engine, title="Senior Backend Engineer"):
    posting_id = add_posting(engine, title, triage="shortlisted", score=60)
    return posting_id


def test_a_posting_must_be_shortlisted_before_a_jd_is_accepted(client, engine):
    posting_id = add_posting(engine, "Backend", triage="new")

    response = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})

    assert response.status_code == 409 and response.json()["error"]["code"] == "not_shortlisted"
    row = scalar(engine, "SELECT jd_text FROM job_posting WHERE id=:i", i=posting_id)
    assert row is None


def test_pasting_a_jd_parses_stores_and_assesses(client, engine):
    posting_id = shortlisted(client, engine)

    response = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})

    assert response.status_code == 200
    body = response.json()
    assert body["reused"] is False
    detail = body["detail"]
    assert detail["job"]["jd_status"] == "full" and detail["job"]["jd_parse_status"] == "parsed"
    assert detail["has_jd"] is True and detail["parse_issues"] == []
    assert [r["text"] for r in detail["requirements"]] == [g.text for g in GOOD]
    assessment = detail["assessment"]
    assert assessment["recommendation"] in {"apply", "apply_as_practice", "skip"}
    assert len(assessment["matches"]) == 4 and all(m["reason"] for m in assessment["matches"])
    assert assessment["career_window"] in {"recent_only", "full_history"}


def test_pasting_the_same_jd_again_calls_no_model(db_url, engine):
    provider = Pipeline(answer(*GOOD))
    client = make_client(db_url, engine, provider)
    posting_id = shortlisted(client, engine)
    first = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN}).json()
    calls = provider.calls

    again = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": "  " + JD_EN + "\n"}).json()

    assert provider.calls == calls and again["reused"] is True
    assert again["detail"]["requirements"] == first["detail"]["requirements"]
    assert again["detail"]["assessment"]["id"] == first["detail"]["assessment"]["id"]


def test_a_parse_that_needs_review_lists_why_and_is_not_assessed(db_url, engine):
    client = make_client(db_url, engine, Pipeline(answer(GOOD[1], BAD)))
    posting_id = shortlisted(client, engine)

    detail = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN}).json()["detail"]

    assert detail["job"]["jd_parse_status"] == "needs_review" and detail["assessment"] is None
    assert [r["text"] for r in detail["requirements"]] == ["Python"]
    issues = detail["parse_issues"]
    assert any(
        i["type"] == "refused_requirement" and i["span"] == "Strong Go and Rust" for i in issues
    )


def test_location_and_visa_requirements_come_back_as_manual_checks(db_url, engine):
    reqs = [GOOD[1], R("Eligible to work in Taiwan", "we do not sponsor visas", category="visa")]
    client = make_client(db_url, engine, Pipeline(answer(*reqs)))
    posting_id = shortlisted(client, engine)

    detail = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN}).json()["detail"]

    visa = next(r for r in detail["requirements"] if r["category"] == "visa")
    assert detail["assessment"]["manual_checks"] == [visa["id"]]
    assert visa["id"] not in {m["requirement_id"] for m in detail["assessment"]["matches"]}


def test_jd_input_errors(client, engine):
    posting_id = shortlisted(client, engine)

    for body, status, code in [
        ({"jd_text": ""}, 422, "validation_error"),
        ({"jd_text": "​​"}, 422, "invalid_input"),
        ({"jd_text": "x" * (MAX_JD_CHARS + 1)}, 413, "jd_too_long"),
        ({}, 422, "validation_error"),
        ({"jd_text": JD_EN, "extra": 1}, 422, "validation_error"),
    ]:
        response = client.put(f"/api/jobs/{posting_id}/jd", json=body)
        assert (response.status_code, response.json()["error"]["code"]) == (status, code), body


def test_a_jd_for_an_unknown_posting(client):
    assert client.put("/api/jobs/999999/jd", json={"jd_text": JD_EN}).status_code == 404


def test_a_model_failure_is_a_502_that_keeps_the_pasted_jd(db_url, engine):
    client = make_client(db_url, engine, Pipeline(LLMRefusalError("m", "cyber")))
    posting_id = shortlisted(client, engine)

    response = client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})

    assert response.status_code == 502
    assert response.json()["error"] == {
        "code": "llm_failed",
        "message": "the language model call failed (LLMRefusalError)",
    }
    detail = client.get(f"/api/jobs/{posting_id}").json()
    assert detail["has_jd"] is True and detail["job"]["jd_parse_status"] == "pending"


def test_the_detail_of_an_unknown_posting(client):
    assert client.get("/api/jobs/999999").status_code == 404


def test_the_detail_of_a_posting_without_a_jd(client, engine):
    posting_id = add_posting(engine, "Backend", score=50)

    detail = client.get(f"/api/jobs/{posting_id}").json()

    assert (
        detail["has_jd"] is False and detail["requirements"] == [] and detail["assessment"] is None
    )


# --- accepting the verified part of a parse -----------------------------------------------------------


def test_accepting_the_requirements_of_a_review_assesses_the_posting(db_url, engine):
    client = make_client(db_url, engine, Pipeline(answer(GOOD[1], BAD)))
    posting_id = shortlisted(client, engine)
    client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})

    response = client.post(f"/api/jobs/{posting_id}/accept-requirements")

    assert response.status_code == 200
    detail = response.json()
    assert detail["job"]["jd_parse_status"] == "parsed"
    assert detail["assessment"] is not None and len(detail["assessment"]["matches"]) == 1
    assert any(
        i["type"] == "refused_requirement" for i in detail["parse_issues"]
    )  # the record stays


def test_only_a_review_can_be_accepted(client, engine):
    posting_id = shortlisted(client, engine)
    client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})  # a clean parse

    clean = client.post(f"/api/jobs/{posting_id}/accept-requirements")
    fresh = client.post(f"/api/jobs/{shortlisted(client, engine, 'Another')}/accept-requirements")

    assert clean.status_code == 409 and clean.json()["error"]["code"] == "not_in_review"
    assert fresh.status_code == 409 and fresh.json()["error"]["code"] == "not_in_review"


def test_nothing_verified_means_nothing_to_accept(db_url, engine):
    client = make_client(db_url, engine, Pipeline(answer(BAD)))
    posting_id = shortlisted(client, engine)
    client.put(f"/api/jobs/{posting_id}/jd", json={"jd_text": JD_EN})

    response = client.post(f"/api/jobs/{posting_id}/accept-requirements")

    assert response.status_code == 409 and response.json()["error"]["code"] == "nothing_to_accept"


def test_accepting_for_an_unknown_posting(client):
    assert client.post("/api/jobs/999999/accept-requirements").status_code == 404


# --- the import ------------------------------------------------------------------------------------


def test_a_manual_import_is_started_and_returns_at_once(client):
    response = client.post("/api/ingest/run")

    assert response.status_code == 202 and response.json() == {"started": True}
    assert client.started.count == 1


def test_a_second_import_while_one_holds_the_lock_is_refused(db_url, engine):
    client = make_client(db_url, engine)
    holder = psycopg.connect(db_url.replace("+psycopg", ""), autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(hashtext('jobagent.ingest'))")

        response = client.post("/api/ingest/run")
    finally:
        holder.close()

    assert response.status_code == 409 and response.json()["error"]["code"] == "import_running"
    assert client.started.count == 0
    assert client.post("/api/ingest/run").status_code == 202  # the lock was released


def test_a_second_manual_start_in_the_same_process_is_refused(db_url, engine):
    started = Started()
    started.error = ApiError(409, "import_running", "an import is already running")
    client = make_client(db_url, engine, started=started)

    response = client.post("/api/ingest/run")

    assert response.status_code == 409 and response.json()["error"]["code"] == "import_running"


def insert_run(engine, status, *, error=None, stats=None, at=NOW, finished=True):
    import json

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ingest_run (trigger, started_at, finished_at, status, "
                "emails_processed, new_jobs, duplicate_jobs, error, source_stats) "
                "VALUES ('scheduled', :t, :f, :s, 4, 3, 2, :e, CAST(:st AS jsonb))"
            ),
            {
                "t": at,
                "f": at if finished else None,
                "s": status,
                "e": error,
                "st": json.dumps(stats or {}),
            },
        )


def test_status_before_any_import(client):
    body = client.get("/api/ingest/status").json()

    assert body == {"running": False, "last_run": None, "last_success_at": None,
                    "parser_alert": None, "needs_reauth": False}  # fmt: skip


def test_status_after_a_good_run_carries_the_parser_alert(client, engine):
    alert = {"failed": 1, "total": 4, "rate": 0.25}
    insert_run(engine, "succeeded", stats={"parser_alert": alert})

    body = client.get("/api/ingest/status").json()

    assert body["last_run"]["status"] == "succeeded" and body["last_run"]["new_jobs"] == 3
    assert body["last_success_at"] == "2026-10-14T06:40:00Z"
    assert (
        body["parser_alert"] == alert and body["needs_reauth"] is False and body["running"] is False
    )


def test_a_token_failure_asks_for_reauthorisation_until_a_later_success(client, engine):
    insert_run(engine, "succeeded", at=NOW - timedelta(days=1))
    insert_run(engine, "failed", error="the Gmail token was refused; run `jobagent gmail auth`")

    failed = client.get("/api/ingest/status").json()

    assert failed["needs_reauth"] is True and failed["last_run"]["status"] == "failed"
    assert failed["last_success_at"] == "2026-10-13T06:40:00Z"  # the home page can show it

    insert_run(engine, "succeeded", at=NOW + timedelta(hours=1))
    assert client.get("/api/ingest/status").json()["needs_reauth"] is False


def test_other_failures_do_not_ask_for_reauthorisation(client, engine):
    insert_run(
        engine, "failed", error="Google could not refresh the token right now; try again later"
    )

    assert client.get("/api/ingest/status").json()["needs_reauth"] is False


def test_a_running_import_is_reported(client, engine):
    insert_run(engine, "running", finished=False)

    body = client.get("/api/ingest/status").json()

    assert body["running"] is True and body["last_run"]["finished_at"] is None


# --- search preferences -----------------------------------------------------------------------------


def test_preference_before_anything_is_saved(client):
    body = client.get("/api/preference").json()

    assert body["exists"] is False and body["preference"]["remote_preference"] == "any"
    assert body["preference"]["hard_filters"] == []


def test_saving_and_reading_a_preference(client):
    wanted = {
        "title_keywords": ["backend", "後端"],
        "exclude_keywords": ["intern"],
        "locations": ["Taipei"],
        "remote_preference": "hybrid",
        "min_salary": {"amount": 70000, "currency": "TWD", "period": "month"},
        "exclude_companies": ["Evil Corp"],
        "preferred_domains": ["payments"],
        "hard_filters": ["exclude_keywords", "min_salary"],
    }

    saved = client.put("/api/preference", json=wanted)
    read = client.get("/api/preference").json()

    assert saved.status_code == 200 and saved.json()["exists"] is True
    assert read["exists"] is True and read["preference"] == wanted


def test_saving_again_replaces_the_preference(client):
    client.put("/api/preference", json={"title_keywords": ["backend"]})
    client.put("/api/preference", json={"locations": ["Tokyo"]})

    assert client.get("/api/preference").json()["preference"]["title_keywords"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"hard_filters": ["locations"]},  # a hard filter with nothing to filter on
        {"remote_preference": "sometimes"},
        {"title_keywords": ["a", "A"]},  # duplicates
        {"min_salary": {"amount": -1, "currency": "TWD", "period": "month"}},
        {"min_salary": {"amount": 1, "currency": "twd", "period": "month"}},
        {"unknown_field": 1},
        {"title_keywords": "backend"},
    ],
)
def test_invalid_preferences_are_refused_and_nothing_is_stored(client, body):
    response = client.put("/api/preference", json=body)

    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"
    assert client.get("/api/preference").json()["exists"] is False


# --- access control ---------------------------------------------------------------------------------


def token_client(db_url, engine):
    return make_client(db_url, engine, auth_mode="token", api_token=TOKEN)


PROTECTED = [
    ("GET", "/api/jobs"),
    ("GET", "/api/jobs/1"),
    ("PATCH", "/api/jobs/1"),
    ("PUT", "/api/jobs/1/jd"),
    ("POST", "/api/jobs/1/accept-requirements"),
    ("POST", "/api/ingest/run"),
    ("GET", "/api/ingest/status"),
    ("GET", "/api/preference"),
    ("PUT", "/api/preference"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_token_mode_refuses_requests_without_a_token(db_url, engine, method, path):
    response = token_client(db_url, engine).request(method, path, json={})

    assert response.status_code == 401
    assert response.json() == {
        "error": {"code": "unauthorized", "message": "a valid bearer token is required"}
    }
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "header",
    [
        f"Bearer {TOKEN}x",
        f"Bearer {TOKEN[:-1]}",
        "Bearer ",
        "Bearer",
        TOKEN,  # no scheme
        f"Basic {TOKEN}",
        f"bearer-{TOKEN}",
        "Bearer wrong",
        f"Bearer  {TOKEN}  extra",
    ],
)
def test_token_mode_refuses_wrong_tokens(db_url, engine, header):
    response = token_client(db_url, engine).get("/api/jobs", headers={"Authorization": header})

    assert response.status_code == 401


def test_token_mode_accepts_the_right_token(db_url, engine):
    client = token_client(db_url, engine)

    assert client.get("/api/jobs", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200
    assert client.get("/api/jobs", headers={"Authorization": f"bearer {TOKEN}"}).status_code == 200


def test_the_health_check_needs_no_token(db_url, engine):
    assert token_client(db_url, engine).get("/api/healthz").status_code == 200


def test_the_token_never_appears_in_a_response(db_url, engine):
    client = token_client(db_url, engine)

    texts = [
        client.get("/api/jobs").text,
        client.get("/api/jobs", headers={"Authorization": f"Bearer {TOKEN}"}).text,
        client.get("/api/jobs", headers={"Authorization": "Bearer nope"}).text,
    ]

    assert all(TOKEN not in t for t in texts)


def test_without_token_mode_no_header_is_needed(client):
    assert client.get("/api/jobs").status_code == 200


def test_the_mode_none_ignores_an_authorization_header(client):
    assert client.get("/api/jobs", headers={"Authorization": "Bearer whatever"}).status_code == 200


def test_concurrent_requests_share_one_engine_safely(client, engine):
    for i in range(5):
        add_posting(engine, f"Job {i}", score=i)
    results: list[int] = []

    def fetch():
        results.append(client.get("/api/jobs").status_code)

    threads = [threading.Thread(target=fetch) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]

    assert results == [200] * 8


# --- what works right now -----------------------------------------------------------------------

API_KEY = "sk-ant-not-a-real-key-0123456789"


def capabilities_client(db_url, engine, *, key=None, embedder="ok", **settings_kw):
    client = make_client(db_url, engine, **settings_kw)
    deps = client.app.state.deps
    deps.llm_settings = LLMSettings(anthropic_api_key=API_KEY) if key else LLMSettings()
    deps.probe_embedder = lambda: embedder
    deps.gmail_settings = GmailSettings(data_dir=Path(deps.settings.data_dir))
    return client, deps


def features(body) -> dict[str, dict]:
    return {f["id"]: f for f in body["features"]}


def test_capabilities_without_a_key_says_the_llm_is_off_and_what_to_set(db_url, engine, tmp_path):
    client, _ = capabilities_client(db_url, engine, data_dir=tmp_path)

    response = client.get("/api/capabilities")

    assert response.status_code == 200
    body = response.json()
    assert body["llm_enabled"] is False
    assert features(body)["jd_parse"]["status"] == "unavailable"
    assert features(body)["jd_parse"]["missing"] == ["ANTHROPIC_API_KEY"]
    assert features(body)["screening_reason"]["status"] == "degraded"
    assert features(body)["retrieval"]["status"] == "available"
    assert body["keys"] == {} and body["keys_checked_at"] is None


def test_capabilities_with_a_key_and_everything_up(db_url, engine, tmp_path):
    client, _ = capabilities_client(db_url, engine, key=True, data_dir=tmp_path)

    body = client.get("/api/capabilities").json()

    assert body["llm_enabled"] is True
    assert features(body)["jd_parse"]["status"] == "available"
    assert features(body)["alert_import"]["status"] == "unavailable"  # no Gmail token in tmp_path
    assert API_KEY not in client.get("/api/capabilities").text


def test_capabilities_reports_an_unreachable_embedder(db_url, engine, tmp_path):
    client, _ = capabilities_client(
        db_url, engine, key=True, embedder="unreachable", data_dir=tmp_path
    )

    body = client.get("/api/capabilities").json()

    assert features(body)["fit_assessment"]["status"] == "unavailable"
    assert features(body)["jd_parse"]["status"] == "available"


def test_online_asks_the_vendor_and_a_rejected_key_is_visible_on_the_home_page(
    db_url, engine, tmp_path, monkeypatch
):
    from jobagent.services import capabilities

    asked = []
    monkeypatch.setattr(
        capabilities,
        "check_keys_online",
        lambda llm, **k: asked.append(1) or {"ANTHROPIC_API_KEY": "rejected"},
    )
    client, _ = capabilities_client(db_url, engine, key=True, data_dir=tmp_path)

    assert client.get("/api/capabilities").json()["keys"] == {}  # plain GET never calls out
    body = client.get("/api/capabilities?online=true").json()

    assert asked == [1]
    assert body["keys"] == {"ANTHROPIC_API_KEY": "rejected"}
    assert body["keys_checked_at"] is not None
    assert body["llm_enabled"] is False
    assert "rejected" in features(body)["jd_parse"]["detail"]
    # the page that only does a plain GET still sees the stored verdict
    assert client.get("/api/capabilities").json()["llm_enabled"] is False


def test_online_checks_are_not_repeated_within_ten_minutes(db_url, engine, tmp_path, monkeypatch):
    from jobagent.services import capabilities

    asked = []
    monkeypatch.setattr(
        capabilities,
        "check_keys_online",
        lambda llm, **k: asked.append(1) or {"ANTHROPIC_API_KEY": "ok"},
    )
    client, _ = capabilities_client(db_url, engine, key=True, data_dir=tmp_path)

    client.get("/api/capabilities?online=true")
    client.get("/api/capabilities?online=true")

    assert asked == [1]


def test_capabilities_needs_the_token_when_auth_is_on(db_url, engine, tmp_path):
    client, _ = capabilities_client(
        db_url, engine, auth_mode="token", api_token=TOKEN, data_dir=tmp_path
    )

    assert client.get("/api/capabilities").status_code == 401
    ok = client.get("/api/capabilities", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200


# --- today's model spend -----------------------------------------------------------------------


def add_llm_call(engine, purpose, cost, *, at=NOW, status="ok", tokens=(10, 5)):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO llm_call (at, purpose, model, input_tokens, output_tokens, "
                "cost_usd, status) VALUES (:at, :p, 'claude-sonnet-5-5', :i, :o, :c, :s)"
            ),
            {"at": at, "p": purpose, "i": tokens[0], "o": tokens[1], "c": cost, "s": status},
        )


@pytest.fixture
def clean_spend(engine):
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE llm_call, budget_reservation"))


def test_llm_usage_adds_up_to_what_llm_call_holds_for_today(client, engine, clean_spend):
    add_llm_call(engine, "Judgements", "0.250000")
    add_llm_call(engine, "Judgements", "0.100000", status="failed", tokens=(7, 3))
    add_llm_call(engine, "Summary", "0.050000")
    add_llm_call(engine, "Summary", "9.000000", at=NOW - timedelta(days=1))  # yesterday: ignored

    body = client.get("/api/llm/usage").json()

    assert isinstance(body["spent_usd"], str)  # money is a decimal string, never a float
    assert Decimal(body["spent_usd"]) == Decimal("0.4")
    assert Decimal(body["spent_usd"]) == sum(Decimal(p["cost_usd"]) for p in body["by_purpose"])
    by = {p["purpose"]: p for p in body["by_purpose"]}
    assert (by["Judgements"]["calls"], by["Judgements"]["failed"]) == (2, 1)
    assert (by["Judgements"]["input_tokens"], by["Judgements"]["output_tokens"]) == (17, 8)
    assert [p["purpose"] for p in body["by_purpose"]] == ["Judgements", "Summary"]  # dearest first
    # NOW is 06:40 UTC = 14:40 in Taipei: the day runs 00:00 to 24:00 local
    assert body["day_start"].startswith("2026-10-14T00:00:00+08:00")
    assert body["day_end"].startswith("2026-10-15T00:00:00+08:00")


def test_llm_usage_shows_the_limits_and_what_is_set_aside(client, engine, clean_spend):
    from jobagent.services import budget

    add_llm_call(engine, "Summary", "1.000000")
    deps = client.app.state.deps
    budget.reserve(
        engine, deps.llm_settings, estimate_usd=Decimal("0.75"), posting_id=None,
        confirm=False, now=NOW, timezone=deps.settings.timezone,
    )  # fmt: skip

    body = client.get("/api/llm/usage").json()

    assert Decimal(body["budget_usd"]) == Decimal("3")
    assert body["confirm_after"] == 3 and body["runs_started"] == 1
    assert Decimal(body["reserved_usd"]) == Decimal("0.75")
    assert Decimal(body["remaining_usd"]) == Decimal("1.25")


def test_llm_usage_with_no_calls_is_zero_not_an_error(client, clean_spend):
    body = client.get("/api/llm/usage").json()

    assert Decimal(body["spent_usd"]) == 0 and body["by_purpose"] == []
    assert Decimal(body["remaining_usd"]) == Decimal("3")


def test_llm_usage_needs_the_token_when_auth_is_on(db_url, engine):
    client = make_client(db_url, engine, auth_mode="token", api_token=TOKEN)

    assert client.get("/api/llm/usage").status_code == 401
    assert (
        client.get("/api/llm/usage", headers={"Authorization": f"Bearer {TOKEN}"}).status_code
        == 200
    )


# --- triage filter (P5-2) ----------------------------------------------------------------------


def test_triage_filter_keeps_only_those_states_and_leaves_the_rest_unchanged(client, engine):
    add_posting(engine, "N", score=50)
    add_posting(engine, "S", triage="shortlisted", score=90)
    add_posting(engine, "D", triage="dismissed", score=80)

    assert titles(client.get("/api/jobs?triage=shortlisted")) == ["S"]
    assert sorted(titles(client.get("/api/jobs?triage=shortlisted&triage=dismissed"))) == ["D", "S"]
    # without the filter nothing changed: dismissed stay hidden
    assert titles(client.get("/api/jobs")) == ["S", "N"]
    # min_score still works together with it
    assert titles(client.get("/api/jobs?triage=shortlisted&min_score=95")) == []
    assert titles(client.get("/api/jobs?min_score=60")) == ["S"]


def test_triage_filter_rejects_unknown_states(client):
    assert client.get("/api/jobs?triage=bogus").status_code in (400, 422)


# --- application marking (P5-3) ----------------------------------------------------------------


def approved_snapshot(engine, posting_id):
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO resume_version (posting_id, career_window, status, approved_at) "
                "VALUES (:p, 'recent_only', 'approved', now()) RETURNING id"
            ),
            {"p": posting_id},
        ).scalar_one()


def test_marking_applied_and_back_and_the_note_and_snapshot(client, engine):
    pid = add_posting(engine, "A", triage="shortlisted")
    snap = approved_snapshot(engine, pid)

    done = client.put(f"/api/jobs/{pid}/application", json={
        "status": "applied", "note": "  via referral ", "resume_version_id": snap})  # fmt: skip
    assert done.status_code == 200, done.text
    body = done.json()
    assert {k: body[k] for k in ("posting_id", "status", "applied_on", "note", "resume_version_id")} == {
        "posting_id": pid, "status": "applied", "applied_on": "2026-10-14",
        "note": "via referral", "resume_version_id": snap,
    }  # fmt: skip

    back = client.put(f"/api/jobs/{pid}/application", json={"status": "preparing"})
    assert back.json()["status"] == "preparing" and back.json()["applied_on"] is None
    assert scalar(engine, "SELECT count(*) FROM application WHERE posting_id = :p", p=pid) == 1

    dated = client.put(f"/api/jobs/{pid}/application",
                       json={"status": "applied", "applied_on": "2026-10-01"})  # fmt: skip
    assert dated.json()["applied_on"] == "2026-10-01"


def test_application_refuses_bad_input(client, engine):
    pid = add_posting(engine, "A", triage="shortlisted")
    other = add_posting(engine, "B", triage="shortlisted")
    draft = scalar(
        engine,
        "INSERT INTO resume_version (posting_id, career_window) VALUES (:p, 'recent_only') RETURNING id",
        p=pid,
    )
    url = f"/api/jobs/{pid}/application"
    assert (
        client.put(url, json={"status": "applied", "resume_version_id": 99999}).status_code == 422
    )
    assert (
        client.put(url, json={"status": "applied", "resume_version_id": draft}).status_code == 422
    )
    foreign = approved_snapshot(engine, other)
    assert (
        client.put(url, json={"status": "applied", "resume_version_id": foreign}).status_code == 422
    )
    assert (
        client.put(url, json={"status": "applied", "applied_on": "2026-10-15"}).status_code == 422
    )
    assert client.put(url, json={"status": "interviewing"}).status_code == 422
    assert client.put("/api/jobs/999999/application", json={"status": "applied"}).status_code == 404


# --- application history: the score at the time of applying -----------------------------------


def add_assessment(engine, posting_id, score, *, used_private=False, model="claude-sonnet-5-5"):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
                "recruiter_summary, career_window, recent_years, total_years, model, "
                "prompt_version, used_private) VALUES (:p, :s, 'apply', 'ok', 'recent_only', "
                "2, 5, :m, 'v', :u)"
            ),
            {"p": posting_id, "s": score, "m": model, "u": used_private},
        )


def test_the_score_is_frozen_when_marked_applied(client, engine):
    pid = add_posting(engine, "A", triage="shortlisted", score=77)
    add_assessment(engine, pid, 84)
    url = f"/api/jobs/{pid}/application"

    applied = client.put(url, json={"status": "applied"}).json()
    assert applied["score"]["screening_score"] == 77
    assert applied["score"]["assessment"]["overall_score"] == 84

    # the posting is assessed again later and scores differently: the history keeps what it was
    add_assessment(engine, pid, 40)
    with engine.begin() as conn:
        conn.execute(text("UPDATE job_screening SET score = 10 WHERE posting_id = :p"), {"p": pid})
    history = client.get("/api/applications").json()
    assert [h["score"]["assessment"]["overall_score"] for h in history] == [84]
    assert history[0]["score"]["screening_score"] == 77
    assert history[0]["company"] == "Acme" and history[0]["applied_on"] == "2026-10-14"

    # editing the note or the date keeps the frozen score
    edited = client.put(url, json={"status": "applied", "note": "referral"}).json()
    assert edited["score"]["assessment"]["overall_score"] == 84

    # unmarking drops it from the history; marking again freezes the scores as they are now
    client.put(url, json={"status": "preparing"})
    assert client.get("/api/applications").json() == []
    again = client.put(url, json={"status": "applied"}).json()
    assert again["score"]["assessment"]["overall_score"] == 40
    assert again["score"]["screening_score"] == 10


def test_get_application_and_the_empty_history(client, engine):
    pid = add_posting(engine, "A", triage="shortlisted")
    assert client.get("/api/applications").json() == []
    assert client.get(f"/api/jobs/{pid}/application").json()["status"] == "none"
    assert client.get("/api/jobs/999999/application").status_code == 404


def test_marking_applied_links_the_newest_approved_snapshot(client, engine):
    pid = add_posting(engine, "A", triage="shortlisted")
    approved_snapshot(engine, pid)
    newest = approved_snapshot(engine, pid)
    done = client.put(f"/api/jobs/{pid}/application", json={"status": "applied"}).json()
    assert done["resume_version_id"] == newest


def test_a_posting_without_scores_still_gets_a_history_line(client, engine):
    pid = add_posting(engine, "A", triage="shortlisted")
    client.put(f"/api/jobs/{pid}/application", json={"status": "applied"})
    score = client.get("/api/applications").json()[0]["score"]
    assert score["screening_score"] is None and score["assessment"] is None


def test_demo_mode_hides_a_score_made_with_private_items(db_url, engine):
    demo = make_client(db_url, engine, demo_mode=True)
    pid = add_posting(engine, "A", triage="shortlisted", score=60)
    add_assessment(engine, pid, 90, used_private=True)
    demo.put(f"/api/jobs/{pid}/application", json={"status": "applied"})
    score = demo.get("/api/applications").json()[0]["score"]
    assert score["assessment"] is None and score["assessment_withheld"] is True
    assert score["screening_score"] == 60
