"""Assess a stored posting against the demo seed in a real pgvector database."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from jobagent.core.fit import Judgement, Judgements, Match, Summary
from jobagent.llm import LLMProvider, PromptLibrary
from jobagent.llm.base import LLMUsage, StructuredResult
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import assess as assess_service
from jobagent.services import database
from jobagent.services import experience as experience_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import fit as repo
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
LIBRARY = PromptLibrary(REPO / "prompts")
AS_OF = date(2026, 10, 14)


class ReadingJudge(LLMProvider):
    """A model that behaves: it reads the JSON it is given and cites the first candidate of
    each requirement, or says gap when there is none. Records what it was offered."""

    def __init__(self) -> None:
        self.offered: dict[str, list[str]] = {}  # requirement text -> candidate ids
        self.calls = 0

    def structured(self, system, user_blocks, schema, *, model, effort=None, max_tokens):
        self.calls += 1
        usage = LLMUsage(1, 1, model, "end_turn")
        if schema is Summary:
            text_ = (
                "A reasonable fit overall. Several requirements are met with evidence. "
                "The remaining gaps are listed in the matrix. Experience level is adequate."
            )
            return StructuredResult(Summary(summary=text_), usage)
        block = next(b for b in user_blocks if getattr(b, "label", "") == "assessment_input")
        entries = json.loads(block.text)["requirements"]
        judgements = []
        for entry in entries:
            ids = [c["id"] for c in entry["candidates"]]
            self.offered[entry["text"]] = ids
            if ids:
                judgements.append(
                    Judgement(
                        requirement_index=entry["index"],
                        verdict="partial",
                        evidence_item_ids=ids[:1],
                        reason="Related work is shown in the cited evidence.",
                    )
                )
            else:
                judgements.append(
                    Judgement(
                        requirement_index=entry["index"],
                        verdict="gap",
                        evidence_item_ids=[],
                        reason="Nothing shows it.",
                    )
                )
        return StructuredResult(Judgements(judgements=judgements), usage)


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


def add_posting(engine, requirements: list[dict]) -> int:
    with engine.begin() as conn:
        posting_id = conn.execute(
            text(
                "INSERT INTO job_posting "
                "(source, company, title, dedupe_key, jd_text, jd_status, jd_parse_status) "
                "VALUES ('manual', 'Acme', 'Backend Engineer', :k, 'Full JD text.', 'full', "
                "'parsed') "
                "RETURNING id"
            ),
            {"k": f"acme|backend|{len(requirements)}"},
        ).scalar_one()
        for r in requirements:
            conn.execute(
                text(
                    "INSERT INTO job_requirement "
                    "(posting_id, text, source_span, type, category, years_min) "
                    "VALUES (:p, :text, :span, :type, :category, :years)"
                ),
                {"p": posting_id, "years": None, "category": "framework", "type": "hard", **r},
            )
    return posting_id


REQUIREMENTS = [
    {"text": "Kafka", "span": "Kafka experience"},
    {"text": "Python", "span": "4+ years of Python", "category": "years", "years": 4},
    {"text": "Kubernetes", "span": "3 years of Kubernetes", "category": "years", "years": 3},
    {"text": "Rust", "span": "Rust a plus", "type": "preferred", "category": "language"},
    {"text": "Eligible to work in Taiwan", "span": "must be eligible", "category": "visa"},
]


def run(db_url, engine, posting_id, **kwargs):
    judge = ReadingJudge()
    record = assess_service.assess_posting(
        Settings(database_url=db_url),
        LLMSettings(),
        judge,
        LIBRARY,
        FakeEmbedder(),
        posting_id,
        as_of=AS_OF,
        engine=engine,
        **kwargs,
    )
    return judge, record


def test_assessment_is_stored_with_a_reasoned_match_per_requirement(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS)

    judge, record = run(db_url, engine, posting_id)

    with engine.connect() as conn:
        assessment = (
            conn.execute(
                text("SELECT * FROM fit_assessment WHERE id = :i"), {"i": record.assessment_id}
            )
            .mappings()
            .one()
        )
        matches = repo.list_matches(conn, record.assessment_id)
        requirement_ids = {
            r.requirement.text: r.id for r in repo.list_requirements(conn, posting_id)
        }
        known_items = {row[0] for row in conn.execute(text("SELECT id FROM experience_item"))}

    result = record.result
    assert assessment["posting_id"] == posting_id
    assert assessment["overall_score"] == result.overall_score
    assert assessment["recommendation"] == result.recommendation
    assert assessment["recruiter_summary"] == result.summary
    assert assessment["model"] == LLMSettings().main_model
    assert assessment["prompt_version"] == result.prompt_version
    # seed roles: python 55 months (4.6 y), kubernetes 33 months (2.8 y), all roles 88 months
    assert (assessment["total_years"], assessment["recent_years"]) == (
        Decimal("7.3"),
        Decimal("2.8"),
    )
    assert assessment["career_window"] == "full_history"  # hard years_min 4 > 2.8

    # one row per matchable requirement (the visa one is not matched), each with a reason
    assert {m.requirement_id for m in matches} == {
        requirement_ids[t] for t in ("Kafka", "Python", "Kubernetes", "Rust")
    }
    assert all(m.reason.strip() for m in matches)
    by_text = {
        t: next(m for m in matches if m.requirement_id == i)
        for t, i in requirement_ids.items()
        if t in {"Kafka", "Python", "Kubernetes", "Rust"}
    }
    assert by_text["Python"].verdict == "met"  # 4.6 >= 4, decided from dates
    assert set(by_text["Python"].evidence_item_ids) == {"dfc-role-backend", "sal-role-fullstack"}
    assert by_text["Kubernetes"].verdict == "partial"  # 2.8 of 3 years
    # every cited item exists, and what the model cited was among what it was offered
    for match in matches:
        assert set(match.evidence_item_ids) <= known_items
    assert by_text["Kafka"].verdict in {"partial", "gap"}
    if by_text["Kafka"].verdict == "partial":
        assert set(by_text["Kafka"].evidence_item_ids) <= set(judge.offered["Kafka"])
    # the model never saw the two years requirements or the visa one
    assert set(judge.offered) <= {"Kafka", "Rust"}
    assert judge.calls == 2  # one judge call, one summary


def test_reassessing_keeps_the_history(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS)

    _, first = run(db_url, engine, posting_id)
    _, second = run(db_url, engine, posting_id)

    assert first.assessment_id != second.assessment_id
    with engine.connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM fit_assessment WHERE posting_id = :p"), {"p": posting_id}
        ).scalar_one()
    assert count == 2


def test_unknown_posting_and_posting_without_requirements(db_url, engine):
    with pytest.raises(assess_service.PostingNotFoundError):
        run(db_url, engine, 999999)
    bare = add_posting(engine, [])
    with pytest.raises(assess_service.NoRequirementsError, match="parsed requirements"):
        run(db_url, engine, bare)


def test_nothing_is_written_when_the_assessment_fails(db_url, engine):
    only_visa = add_posting(
        engine, [{"text": "Work permit", "span": "work permit", "category": "visa"}]
    )

    from jobagent.core.fit import AssessmentError

    with pytest.raises(AssessmentError):
        run(db_url, engine, only_visa)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM fit_assessment")).scalar_one() == 0


def test_the_whole_assessment_is_written_or_none_of_it(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS[:1])
    bad = (Match(987654321, "gap", (), "points at no requirement", "model"),)

    with pytest.raises(IntegrityError), engine.begin() as conn:
        repo.insert_assessment(
            conn,
            posting_id,
            overall_score=10,
            recommendation="skip",
            summary="s",
            window="full_history",
            recent_years=Decimal("0.0"),
            total_years=Decimal("0.0"),
            model="m",
            prompt_version="p",
            used_private=False,
            matches=bad,
        )

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM fit_assessment")).scalar_one() == 0


def test_the_database_itself_refuses_met_without_evidence(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS[:1])
    with engine.begin() as conn:
        requirement_id = repo.list_requirements(conn, posting_id)[0].id
        assessment_id = repo.insert_assessment(
            conn,
            posting_id,
            overall_score=10,
            recommendation="skip",
            summary="s",
            window="full_history",
            recent_years=Decimal("0.0"),
            total_years=Decimal("0.0"),
            model="m",
            prompt_version="p",
            used_private=False,
            matches=(),
        )

    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO requirement_match (assessment_id, requirement_id, verdict, "
                "evidence_item_ids, reason) VALUES (:a, :r, 'met', '{}', 'x')"
            ),
            {"a": assessment_id, "r": requirement_id},
        )


def test_every_model_call_of_an_assessment_is_recorded_against_its_posting(db_url, engine):
    from jobagent.services.runtime import recording_provider

    posting_id = add_posting(engine, REQUIREMENTS[:2])
    provider = recording_provider(ReadingJudge(), engine, LLMSettings())

    assess_service.assess_posting(
        Settings(database_url=db_url),
        LLMSettings(),
        provider,
        LIBRARY,
        FakeEmbedder(),
        posting_id,
        as_of=AS_OF,
        engine=engine,
    )

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT purpose, model, input_tokens, output_tokens, cost_usd, status, "
                "posting_id, prompt_label FROM llm_call ORDER BY id"
            )
        ).all()
    assert {r.purpose for r in rows} == {"Judgements", "Summary"}
    assert all(r.posting_id == posting_id and r.status == "ok" for r in rows)
    assert all(r.model == LLMSettings().main_model and r.cost_usd > 0 for r in rows)
    assert all(r.input_tokens == 1 and len(r.prompt_label) == 12 for r in rows)


def test_demo_mode_ignores_include_private(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS[:1])
    judge = ReadingJudge()

    assess_service.assess_posting(
        Settings(database_url=db_url, demo_mode=True),
        LLMSettings(),
        judge,
        LIBRARY,
        FakeEmbedder(),
        posting_id,
        as_of=AS_OF,
        include_private=True,
        engine=engine,
    )

    with engine.connect() as conn:
        private = {
            row[0]
            for row in conn.execute(
                text("SELECT id FROM experience_item WHERE visibility = 'private'")
            )
        }
    assert private and not (set(judge.offered.get("Kafka", [])) & private)


def test_an_assessment_records_whether_private_items_were_in_view(db_url, engine):
    def used_private(*, demo_mode: bool, include_private: bool) -> bool:
        posting_id = add_posting(engine, REQUIREMENTS[:1])
        assess_service.assess_posting(
            Settings(database_url=db_url, demo_mode=demo_mode),
            LLMSettings(),
            ReadingJudge(),
            LIBRARY,
            FakeEmbedder(),
            posting_id,
            as_of=AS_OF,
            include_private=include_private,
            engine=engine,
        )
        with engine.connect() as conn:
            return conn.execute(
                text("SELECT used_private FROM fit_assessment WHERE posting_id = :p"),
                {"p": posting_id},
            ).scalar_one()

    assert used_private(demo_mode=False, include_private=False) is False
    assert used_private(demo_mode=False, include_private=True) is True
    assert used_private(demo_mode=True, include_private=True) is False  # demo ignores the request


def test_an_assessment_made_with_private_items_is_withheld_when_demo_mode_is_switched_on(
    db_url, engine
):
    """Write path to read path: assess for real with private items allowed, then read the detail
    in demo mode."""
    from jobagent.services import jobs as jobs_service

    posting_id = add_posting(engine, REQUIREMENTS[:1])
    assess_service.assess_posting(
        Settings(database_url=db_url),
        LLMSettings(),
        ReadingJudge(),
        LIBRARY,
        FakeEmbedder(),
        posting_id,
        as_of=AS_OF,
        include_private=True,
        engine=engine,
    )

    normal = jobs_service.get_job_detail(engine, posting_id, include_private=True)
    demo = jobs_service.get_job_detail(engine, posting_id, include_private=False)

    assert normal.assessment is not None and normal.assessment_withheld is False
    assert demo.assessment is None and demo.assessment_withheld is True


def test_demo_mode_ignores_private_roles_when_measuring_tenure(db_url, engine):
    """A private role (say, a long earlier job) must not change the years that demo mode shows."""
    private_role = "zz-private-early-role"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO experience_item (id, kind, org, period_start, period_end, text, "
                "metrics, tags, status, visibility, counts_toward_tenure, search_text, active, "
                "content_hash) VALUES (:id, 'role', 'Early Co', '1990-01-01', '2000-01-01', "
                "'An early job.', '{}', '{}', 'done', 'private', true, 'early job', true, 'h')"
            ),
            {"id": private_role},
        )
    try:

        def total_years(*, demo_mode: bool, include_private: bool) -> float:
            posting_id = add_posting(engine, REQUIREMENTS[:1])
            assess_service.assess_posting(
                Settings(database_url=db_url, demo_mode=demo_mode),
                LLMSettings(),
                ReadingJudge(),
                LIBRARY,
                FakeEmbedder(),
                posting_id,
                as_of=AS_OF,
                include_private=include_private,
                engine=engine,
            )
            with engine.connect() as conn:
                return float(
                    conn.execute(
                        text("SELECT total_years FROM fit_assessment WHERE posting_id = :p"),
                        {"p": posting_id},
                    ).scalar_one()
                )

        public_only = total_years(demo_mode=False, include_private=False)
        with_private = total_years(demo_mode=False, include_private=True)
        demo_asking = total_years(demo_mode=True, include_private=True)

        assert with_private > public_only  # the control: the private role does count when allowed
        assert demo_asking == public_only
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM experience_item WHERE id = :id"), {"id": private_role})


def test_requirements_replaced_while_assessing_give_a_typed_error(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS)

    class ReplacesTheJdMidway(ReadingJudge):
        def structured(self, system, user_blocks, schema, **kwargs):
            if schema is Judgements:  # a new JD lands while the model is judging
                with engine.begin() as conn:
                    conn.execute(
                        text("DELETE FROM job_requirement WHERE posting_id = :p"), {"p": posting_id}
                    )
            return super().structured(system, user_blocks, schema, **kwargs)

    with pytest.raises(assess_service.RequirementsChangedError, match="run it again"):
        assess_service.assess_posting(
            Settings(database_url=db_url),
            LLMSettings(),
            ReplacesTheJdMidway(),
            LIBRARY,
            FakeEmbedder(),
            posting_id,
            as_of=AS_OF,
            engine=engine,
        )

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM fit_assessment")).scalar_one() == 0


def test_roles_carry_their_organisation(db_url, engine):
    with engine.connect() as conn:
        roles = repo.list_roles(conn, include_private=False)

    assert {r.id: r.org for r in roles}["dfc-role-backend"] == "Demo Freight Co."


def test_a_role_that_does_not_count_is_listed_and_searchable_but_adds_no_years(db_url, engine):
    with engine.connect() as conn:
        roles = {r.id: r for r in repo.list_roles(conn, include_private=False)}
    intern = roles["scl-role-intern"]
    assert intern.counts_toward_tenure is False
    assert roles["dfc-role-backend"].counts_toward_tenure is True

    # it is still found as evidence ...
    hits = experience_service.search(
        Settings(database_url=db_url),
        "summer intern university research lab",
        embedder=FakeEmbedder(),
    )
    assert "scl-role-intern" in [h.id for h in hits]
    # ... but the years are those of the other roles only (88 months = 7.3 years, not 91 / 7.6)
    posting_id = add_posting(engine, REQUIREMENTS)
    _, record = run(db_url, engine, posting_id)
    with engine.connect() as conn:
        total = conn.execute(
            text("SELECT total_years FROM fit_assessment WHERE id = :i"),
            {"i": record.assessment_id},
        ).scalar_one()
    assert total == Decimal("7.3")


def test_flipping_the_flag_in_the_yaml_changes_the_years_on_the_next_import(
    postgres_admin_url, tmp_path
):
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    settings = Settings(database_url=url)
    yaml_text = DEMO_SEED.read_text(encoding="utf-8")
    counted = tmp_path / "experience.yaml"
    counted.write_text(yaml_text.replace("  counts_toward_tenure: false\n", ""), encoding="utf-8")
    experience_service.import_experience(counted, settings, embedder=FakeEmbedder())
    engine = make_engine(url)
    try:
        with engine.connect() as conn:
            assert {
                r.id: r.counts_toward_tenure for r in repo.list_roles(conn, include_private=False)
            }["scl-role-intern"]
        experience_service.import_experience(DEMO_SEED, settings, embedder=FakeEmbedder())
        with engine.connect() as conn:
            assert not {
                r.id: r.counts_toward_tenure for r in repo.list_roles(conn, include_private=False)
            }["scl-role-intern"]
    finally:
        engine.dispose()


def test_the_requirements_changed_error_leaves_no_database_error_behind(db_url, engine):
    posting_id = add_posting(engine, REQUIREMENTS)

    class ReplacesTheJdMidway(ReadingJudge):
        def structured(self, system, user_blocks, schema, **kwargs):
            if schema is Judgements:
                with engine.begin() as conn:
                    conn.execute(
                        text("DELETE FROM job_requirement WHERE posting_id = :p"), {"p": posting_id}
                    )
            return super().structured(system, user_blocks, schema, **kwargs)

    with pytest.raises(assess_service.RequirementsChangedError) as caught:
        assess_service.assess_posting(
            Settings(database_url=db_url),
            LLMSettings(),
            ReplacesTheJdMidway(),
            LIBRARY,
            FakeEmbedder(),
            posting_id,
            as_of=AS_OF,
            engine=engine,
        )

    error = caught.value
    assert error.__cause__ is None and error.__context__ is None
    assert "INSERT" not in str(error) and "requirement_match" not in str(error)
