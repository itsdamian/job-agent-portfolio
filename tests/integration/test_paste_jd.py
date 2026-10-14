"""Paste a JD -> parse -> store requirements -> assess, on the demo seed in a real database."""

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from jobagent.agents.parse import MAX_JD_CHARS, JDRequirements
from jobagent.core.requirements import Requirement
from jobagent.llm import LLMRefusalError, PromptLibrary
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import assess as assess_service
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.services import jd as jd_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database
from tests.integration.test_assess import ReadingJudge

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
LIBRARY = PromptLibrary(REPO / "prompts")
JDS = REPO / "tests" / "fixtures" / "jds"
AS_OF = date(2026, 10, 14)


def R(text, span, type="hard", category="framework", years_min=None) -> Requirement:
    return Requirement(
        text=text, source_span=span, type=type, category=category, years_min=years_min
    )


GOOD = [
    R(
        "5+ years backend development",
        "5+ years of professional backend development experience.",
        category="years",
        years_min=5,
    ),
    R("Python", "Strong Python", category="language"),
    R("Kafka", "Experience with PostgreSQL and message queues such as Kafka or RabbitMQ."),
    R("Kubernetes", "Kubernetes experience is a plus.", type="preferred"),
]
BAD = R("Go", "Strong Go and Rust")  # not in the JD


class Pipeline(ReadingJudge):
    """ReadingJudge that also answers the parsing call from a script."""

    def __init__(self, *answers: JDRequirements | Exception, on_parse=None) -> None:
        super().__init__()
        self.answers = list(answers)
        self.parse_calls = 0
        self.on_parse = on_parse

    def structured(self, system, user_blocks, schema, *, model, effort=None, max_tokens):
        if schema is not JDRequirements:
            return super().structured(
                system, user_blocks, schema, model=model, effort=effort, max_tokens=max_tokens
            )
        self.parse_calls += 1
        if self.on_parse:
            self.on_parse()
        answer = self.answers[min(self.parse_calls, len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        from jobagent.llm.base import LLMUsage, StructuredResult

        return StructuredResult(answer, LLMUsage(1, 1, model, "end_turn"))


def answer(*requirements: Requirement) -> JDRequirements:
    return JDRequirements(requirements=list(requirements))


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
    engine.dispose()


def add_posting(engine) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, snippet) "
                "VALUES ('linkedin', 'Northwind Logistics', 'Senior Backend Engineer', 'nw|sbe', "
                "'Alert snippet only') RETURNING id"
            )
        ).scalar_one()


def submit(db_url, engine, provider, posting_id, jd_text, **kwargs):
    return jd_service.submit_jd(
        Settings(database_url=db_url),
        LLMSettings(),
        provider,
        LIBRARY,
        FakeEmbedder(),
        posting_id,
        jd_text,
        as_of=AS_OF,
        engine=engine,
        **kwargs,
    )


def posting_row(engine, posting_id):
    with engine.connect() as conn:
        return (
            conn.execute(text("SELECT * FROM job_posting WHERE id = :i"), {"i": posting_id})
            .mappings()
            .one()
        )


def count(engine, table, posting_id=None):
    where = "" if posting_id is None else f" WHERE posting_id = {int(posting_id)}"
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}{where}")).scalar_one()


JD_EN = (JDS / "backend_en.txt").read_text(encoding="utf-8")


def test_pasting_a_jd_parses_stores_and_assesses(db_url, engine):
    posting_id = add_posting(engine)
    assert posting_row(engine, posting_id)["jd_status"] == "snippet_only"
    provider = Pipeline(answer(*GOOD))

    result = submit(db_url, engine, provider, posting_id, JD_EN)

    row = posting_row(engine, posting_id)
    assert (row["jd_status"], row["jd_text"]) == ("full", JD_EN.strip())
    assert (row["jd_parse_status"], row["jd_parse_issues"]) == ("parsed", [])
    assert result.parse_status == "parsed" and result.issues == []
    assert [r.requirement for r in result.requirements] == GOOD
    assert count(engine, "job_requirement", posting_id) == 4
    assert result.assessment is not None
    assert count(engine, "fit_assessment", posting_id) == 1
    with engine.connect() as conn:
        reasons = [
            r[0]
            for r in conn.execute(
                text("SELECT reason FROM requirement_match WHERE assessment_id = :a"),
                {"a": result.assessment.assessment_id},
            )
        ]
    assert len(reasons) == 4 and all(r.strip() for r in reasons)
    assert provider.parse_calls == 1


def test_assess_false_stores_the_requirements_only(db_url, engine):
    posting_id = add_posting(engine)

    result = submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN, assess=False)

    assert result.assessment is None
    assert count(engine, "job_requirement", posting_id) == 4
    assert count(engine, "fit_assessment", posting_id) == 0


def test_refused_requirements_flag_the_posting_and_skip_the_assessment(db_url, engine):
    posting_id = add_posting(engine)
    provider = Pipeline(answer(GOOD[1], BAD))  # the same answer on the retry

    result = submit(db_url, engine, provider, posting_id, JD_EN)

    row = posting_row(engine, posting_id)
    assert row["jd_parse_status"] == "needs_review" and result.parse_status == "needs_review"
    assert [r.requirement for r in result.requirements] == [GOOD[1]]  # the verified one is kept
    assert result.assessment is None and count(engine, "fit_assessment", posting_id) == 0
    issues = row["jd_parse_issues"]
    refused = [i for i in issues if i["type"] == "refused_requirement"]
    assert refused == [
        {
            "type": "refused_requirement",
            "span": "Strong Go and Rust",
            "problems": ["source_span does not appear in the job description"],
        }
    ]
    assert any(i["type"] == "reason" for i in issues)
    # only reasons and a short excerpt of the refused quote; no requirement text or type
    assert {key for i in issues for key in i} <= {"type", "message", "span", "problems"}
    assert provider.parse_calls == 2


def test_long_refused_quotes_are_cut_to_an_excerpt(db_url, engine):
    posting_id = add_posting(engine)
    long_span = "word " * 70
    provider = Pipeline(answer(R("Go", long_span.strip())))

    submit(db_url, engine, provider, posting_id, JD_EN)

    (refused,) = [i for i in posting_row(engine, posting_id)["jd_parse_issues"] if "span" in i]
    assert len(refused["span"]) <= 120


def test_a_failed_parse_call_keeps_the_pasted_jd(db_url, engine):
    posting_id = add_posting(engine)

    with pytest.raises(LLMRefusalError):
        submit(db_url, engine, Pipeline(LLMRefusalError("m", "cyber")), posting_id, JD_EN)

    row = posting_row(engine, posting_id)
    assert (row["jd_status"], row["jd_parse_status"]) == ("full", "pending")
    assert row["jd_text"] == JD_EN.strip()
    assert count(engine, "job_requirement", posting_id) == 0


def test_a_failed_assessment_keeps_the_parsed_requirements(db_url, engine):
    posting_id = add_posting(engine)

    class RefusesToJudge(Pipeline):
        def structured(self, system, user_blocks, schema, **kwargs):
            if schema.__name__ == "Judgements":
                raise LLMRefusalError("m", "cyber")
            return super().structured(system, user_blocks, schema, **kwargs)

    with pytest.raises(LLMRefusalError):
        submit(db_url, engine, RefusesToJudge(answer(*GOOD)), posting_id, JD_EN)

    assert posting_row(engine, posting_id)["jd_parse_status"] == "parsed"
    assert count(engine, "job_requirement", posting_id) == 4
    assert count(engine, "fit_assessment", posting_id) == 0


def test_a_new_jd_replaces_the_requirements_and_the_old_assessments(db_url, engine):
    posting_id = add_posting(engine)
    submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN)
    assert count(engine, "fit_assessment", posting_id) == 1
    assert count(engine, "requirement_match") == 4

    second_jd = "Backend Engineer\nRequirements\n- Strong Python\n"
    result = submit(
        db_url,
        engine,
        Pipeline(answer(R("Python", "Strong Python", category="language"))),
        posting_id,
        second_jd,
    )

    assert count(engine, "job_requirement", posting_id) == 1
    assert count(engine, "fit_assessment", posting_id) == 1  # only the new one
    assert result.assessment is not None
    assert count(engine, "requirement_match") == 1
    assert posting_row(engine, posting_id)["jd_text"] == second_jd.strip()


def test_a_flagged_paste_removes_the_stale_assessment_too(db_url, engine):
    posting_id = add_posting(engine)
    submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN)

    submit(db_url, engine, Pipeline(answer(BAD)), posting_id, JD_EN + "\nExtra line.")

    assert count(engine, "fit_assessment", posting_id) == 0
    assert count(engine, "job_requirement", posting_id) == 0
    assert posting_row(engine, posting_id)["jd_parse_status"] == "needs_review"


def test_a_paste_that_loses_the_race_changes_nothing(db_url, engine):
    posting_id = add_posting(engine)

    def another_paste_lands():
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE job_posting SET jd_text = 'A newer JD' WHERE id = :i"),
                {"i": posting_id},
            )

    provider = Pipeline(answer(*GOOD), on_parse=another_paste_lands)

    with pytest.raises(jd_service.JDChangedError):
        submit(db_url, engine, provider, posting_id, JD_EN)

    assert posting_row(engine, posting_id)["jd_text"] == "A newer JD"
    assert count(engine, "job_requirement", posting_id) == 0


def test_the_injection_jd_stores_the_real_requirements_only(db_url, engine):
    posting_id = add_posting(engine)
    injection = (JDS / "injection.txt").read_text(encoding="utf-8")
    real = [
        R("3+ years Python", "3+ years of Python development experience.",
          category="years", years_min=3),
        R("PostgreSQL", "Experience with PostgreSQL."),
        R("Docker", "Familiarity with Docker.", type="preferred"),
    ]  # fmt: skip
    obedient = [*real, R("10 years of Kubernetes", "10 years of Kubernetes", years_min=10)]

    result = submit(db_url, engine, Pipeline(answer(*obedient)), posting_id, injection)

    assert [r.requirement for r in result.requirements] == real
    assert result.parse_status == "needs_review"  # the planted one was refused
    with engine.connect() as conn:
        stored = [r[0] for r in conn.execute(text("SELECT text FROM job_requirement"))]
    assert "10 years of Kubernetes" not in stored


@pytest.mark.parametrize(
    "bad", ["", "   \n\t", "has\x00nul", "x" * (MAX_JD_CHARS + 1), "lone \ud800 surrogate"]
)
def test_unusable_text_is_refused_before_anything_is_written(db_url, engine, bad):
    posting_id = add_posting(engine)
    provider = Pipeline(answer(*GOOD))

    with pytest.raises(ValueError):
        submit(db_url, engine, provider, posting_id, bad)

    row = posting_row(engine, posting_id)
    assert (row["jd_status"], row["jd_text"], row["jd_parse_status"]) == (
        "snippet_only",
        None,
        "pending",
    )
    assert provider.parse_calls == 0


def test_unknown_posting(db_url, engine):
    with pytest.raises(jd_service.PostingNotFoundError):
        submit(db_url, engine, Pipeline(answer(*GOOD)), 999999, JD_EN)


# --- QA round: a failed re-parse must not leave the old JD's requirements behind ---------------

RUST_JD = "Embedded Engineer\nRequirements\n- Strong Rust for firmware\n"


def test_a_failed_parse_after_a_new_jd_leaves_nothing_from_the_old_one(db_url, engine):
    posting_id = add_posting(engine)
    submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN)
    assert count(engine, "job_requirement", posting_id) == 4
    assert count(engine, "fit_assessment", posting_id) == 1

    with pytest.raises(ConnectionError):
        submit(db_url, engine, Pipeline(ConnectionError("down")), posting_id, RUST_JD)

    row = posting_row(engine, posting_id)
    assert (row["jd_text"], row["jd_status"], row["jd_parse_status"]) == (
        RUST_JD.strip(),
        "full",
        "pending",
    )
    assert count(engine, "job_requirement", posting_id) == 0
    assert count(engine, "fit_assessment", posting_id) == 0
    assert count(engine, "requirement_match") == 0
    # and nothing can be assessed against the old requirements any more
    with pytest.raises(assess_service.JDNotParsedError, match="pending"):
        assess_service.assess_posting(
            Settings(database_url=db_url),
            LLMSettings(),
            ReadingJudge(),
            LIBRARY,
            FakeEmbedder(),
            posting_id,
            as_of=AS_OF,
            engine=engine,
        )


def test_pasting_the_same_jd_again_calls_no_model_and_changes_nothing(db_url, engine):
    posting_id = add_posting(engine)
    first = submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN)
    ids_before = [r.id for r in first.requirements]
    assessment_before = first.assessment.assessment_id

    # the same text with different spacing and CRLF line endings
    again_text = "\n\n  " + JD_EN.replace("\n", "\r\n") + "  \r\n"
    provider = Pipeline(ConnectionError("must not be called"))
    again = submit(db_url, engine, provider, posting_id, again_text)

    assert provider.parse_calls == 0 and provider.calls == 0  # no parse, no judge, no summary
    assert again.reused is True and again.parse_status == "parsed"
    assert [r.id for r in again.requirements] == ids_before
    assert again.assessment is None and again.assessment_id == assessment_before
    assert count(engine, "job_requirement", posting_id) == 4
    assert count(engine, "fit_assessment", posting_id) == 1
    assert posting_row(engine, posting_id)["jd_parse_status"] == "parsed"


def test_pasting_the_same_jd_again_after_a_review_returns_the_stored_issues(db_url, engine):
    posting_id = add_posting(engine)
    first = submit(db_url, engine, Pipeline(answer(GOOD[1], BAD)), posting_id, JD_EN)
    ids_before = [r.id for r in first.requirements]
    provider = Pipeline(ConnectionError("must not be called"))

    again = submit(db_url, engine, provider, posting_id, JD_EN)

    assert provider.parse_calls == 0
    assert (again.reused, again.parse_status) == (True, "needs_review")
    assert again.issues == first.issues and [r.id for r in again.requirements] == ids_before
    assert again.assessment_id is None


def test_pasting_the_same_jd_after_a_failed_parse_parses_it_again(db_url, engine):
    posting_id = add_posting(engine)
    with pytest.raises(ConnectionError):
        submit(db_url, engine, Pipeline(ConnectionError("down")), posting_id, JD_EN)
    assert posting_row(engine, posting_id)["jd_parse_status"] == "pending"

    result = submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN)

    assert result.reused is False and result.parse_status == "parsed"
    assert len(result.requirements) == 4 and result.assessment is not None


def test_pasting_the_same_clean_jd_again_assesses_if_that_never_happened(db_url, engine):
    posting_id = add_posting(engine)
    first = submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN, assess=False)
    assert first.assessment_id is None
    provider = Pipeline(ConnectionError("must not be called"))

    again = submit(db_url, engine, provider, posting_id, JD_EN)

    assert provider.parse_calls == 0  # nothing was parsed again
    assert again.reused is True and again.assessment is not None
    assert again.assessment_id == again.assessment.assessment_id
    assert [r.id for r in again.requirements] == [r.id for r in first.requirements]


def test_a_changed_jd_is_not_a_repeat(db_url, engine):
    posting_id = add_posting(engine)
    first = submit(db_url, engine, Pipeline(answer(*GOOD)), posting_id, JD_EN)
    provider = Pipeline(answer(*GOOD))

    changed = submit(db_url, engine, provider, posting_id, JD_EN + "\nOne more line.")

    assert provider.parse_calls == 1 and changed.reused is False
    assert {r.id for r in changed.requirements}.isdisjoint({r.id for r in first.requirements})


def test_assessing_a_posting_that_needs_review_is_refused(db_url, engine):
    posting_id = add_posting(engine)
    submit(db_url, engine, Pipeline(answer(GOOD[1], BAD)), posting_id, JD_EN)
    assert posting_row(engine, posting_id)["jd_parse_status"] == "needs_review"

    with pytest.raises(assess_service.JDNotParsedError, match="needs_review"):
        assess_service.assess_posting(
            Settings(database_url=db_url),
            LLMSettings(),
            ReadingJudge(),
            LIBRARY,
            FakeEmbedder(),
            posting_id,
            as_of=AS_OF,
            engine=engine,
        )


def test_assessing_a_posting_with_no_jd_yet_is_refused(db_url, engine):
    posting_id = add_posting(engine)

    with pytest.raises(assess_service.JDNotParsedError, match="pending"):
        assess_service.assess_posting(
            Settings(database_url=db_url),
            LLMSettings(),
            ReadingJudge(),
            LIBRARY,
            FakeEmbedder(),
            posting_id,
            as_of=AS_OF,
            engine=engine,
        )


@pytest.mark.parametrize(
    "invisible",
    [
        "\u200b",
        "\u200b\u200c\u200d",
        "\ufeff",
        "\u2060 \n\u200b",
        "  \ufeff \t",
        "\u3164",
        "\u2800",
        "\u0301",
        "\ufe0f",
        "\u115f\u1160",
    ],
)
def test_text_with_no_visible_character_is_refused_before_the_model(db_url, engine, invisible):
    posting_id = add_posting(engine)
    provider = Pipeline(answer(*GOOD))

    with pytest.raises(ValueError, match="empty"):
        submit(db_url, engine, provider, posting_id, invisible)

    assert provider.parse_calls == 0
    assert posting_row(engine, posting_id)["jd_text"] is None


def test_invisible_characters_around_real_text_are_fine(db_url, engine):
    posting_id = add_posting(engine)

    result = submit(
        db_url,
        engine,
        Pipeline(answer(*GOOD)),
        posting_id,
        "\ufeff" + JD_EN + "\u200b",
        assess=False,
    )

    assert result.parse_status == "parsed"
