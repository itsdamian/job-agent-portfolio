"""The retrieval evaluation in CI (spec R5.3, R5.7): a fake embedder, so only the word route,
the pipeline and the filter assertions mean anything; vector numbers are measured by hand."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.eval.runners import retrieval
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.services import evaluation
from jobagent.settings import Settings

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "seed" / "demo" / "experience.yaml"
DATASET = REPO / "seed" / "evals" / "retrieval.yaml"


@pytest.fixture
def settings(empty_db_url):
    return Settings(_env_file=None, database_url=empty_db_url)


def databases(url: str) -> set[str]:
    engine = create_engine(url)
    with engine.connect() as conn:
        names = set(conn.execute(text("SELECT datname FROM pg_database")).scalars())
    engine.dispose()
    return {n for n in names if n.startswith(evaluation.DATABASE_PREFIX)}


def tables(url: str) -> int:
    engine = create_engine(url)
    with engine.connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
        ).scalar_one()
    engine.dispose()
    return count


def test_the_set_covers_every_question_type_at_least_three_times():
    queries = retrieval.load_dataset(DATASET)
    assert len(queries) >= 30
    for kind in retrieval.TYPES:
        assert sum(q.type == kind for q in queries) >= 3, kind
    assert {q.split for q in queries} == {"dev", "holdout"}


def test_a_run_reports_every_route_leaks_nothing_and_leaves_no_trace(settings):
    queries = retrieval.load_dataset(DATASET)
    with evaluation.seeded_index(settings, SEED, embedder=FakeEmbedder()) as index:
        report = retrieval.run(index, queries)

    assert report["leaks"] == []
    assert set(report["overall"]) == set(retrieval.ROUTES)
    # the word route is real: exact names are found
    assert report["by_type"]["proper_noun"]["lexical"]["recall@10"] == 1.0
    assert "false_recall" in report["overall"]["fused"]
    assert "Hold-out" in retrieval.to_markdown(report)
    assert "Kafka" not in retrieval.to_json(report)  # ids and numbers only
    assert databases(settings.database_url) == set()
    assert tables(settings.database_url) == 0  # the configured database was never touched


def test_the_scratch_database_is_removed_after_a_failure(settings):
    with pytest.raises(RuntimeError):
        with evaluation.seeded_index(settings, SEED, embedder=FakeEmbedder()):
            assert databases(settings.database_url)
            raise RuntimeError("boom")
    assert databases(settings.database_url) == set()


def test_a_private_item_that_can_be_retrieved_fails_the_run(settings):
    queries = retrieval.load_dataset(DATASET)

    class Leaky(evaluation.Index):
        def lexical(self, query, tags, include_private):
            return super().lexical(query, tags, True)

    with evaluation.seeded_index(settings, SEED, embedder=FakeEmbedder()) as index:
        report = retrieval.run(Leaky(index.engine, index.embedder), queries)

    assert any("plh-on-call" in leak["ids"] for leak in report["leaks"])


def test_a_label_for_an_item_that_does_not_exist_stops_the_run(settings):
    queries = retrieval.load_dataset(DATASET)
    renamed = [replace(queries[0], relevant={"no-such-item": 2}), *queries[1:]]
    with evaluation.seeded_index(settings, SEED, embedder=FakeEmbedder()) as index:
        with pytest.raises(retrieval.DatasetError, match="no-such-item"):
            retrieval.run(index, renamed)


def test_a_drop_of_more_than_three_points_is_a_regression():
    def report(value, model="m"):
        return {
            "embedder": {"model": model},
            "overall": {"fused": dict.fromkeys(retrieval.MAIN_METRICS, value)},
        }

    assert retrieval.regressions(report(0.78), report(0.80)) == []
    assert len(retrieval.regressions(report(0.76), report(0.80))) == 3
    with pytest.raises(retrieval.DatasetError):
        retrieval.regressions(report(0.8), report(0.8, "other"))


def test_the_command_fails_on_a_regression_and_on_a_missing_label(
    empty_db_url, tmp_path, monkeypatch
):
    monkeypatch.chdir(REPO)
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", empty_db_url)
    monkeypatch.setattr(evaluation, "embedder_from_settings", lambda _: FakeEmbedder())
    runner = CliRunner()
    saved = tmp_path / "base.json"

    first = runner.invoke(app, ["eval", "retrieval", "--save", str(saved)])
    assert first.exit_code == 0, first.output
    assert runner.invoke(app, ["eval", "retrieval", "--baseline", str(saved)]).exit_code == 0

    baseline = json.loads(saved.read_text())
    baseline["overall"]["fused"] = dict.fromkeys(baseline["overall"]["fused"], 1.0)
    saved.write_text(json.dumps(baseline))
    worse = runner.invoke(app, ["eval", "retrieval", "--baseline", str(saved)])
    assert worse.exit_code == 1 and "REGRESSION" in worse.output

    labels = tmp_path / "set.yaml"
    labels.write_text("- {id: a, type: multi, split: dev, query: x, relevant: {no-such-item: 2}}\n")
    missing = runner.invoke(app, ["eval", "retrieval", "--dataset", str(labels)])
    assert missing.exit_code != 0 and "no-such-item" in missing.output
