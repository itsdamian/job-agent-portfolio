"""Switching the embedding model: refuse to mix vectors, rebuild all or nothing (spec R4)."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mcp import Client
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.mcp.server import build_server
from jobagent.mcp.tools import McpDeps
from jobagent.retrieval.compat import EmbeddingMismatchError, check_compatible
from jobagent.retrieval.embedder import DEFAULT_INFO, EmbedderServerError, FakeEmbedder
from jobagent.services import database, embeddings
from jobagent.services import experience as experience_service
from jobagent.settings import LLMSettings, Settings
from tests.integration.test_api import make_client
from tests.integration.test_mcp import add_posting

YAML = """\
- id: kafka-01
  kind: project
  org: Acme
  period_start: 2024-01
  text: Built a Kafka based asynchronous pipeline.
  tags: [kafka]
  status: done
  visibility: public
- id: react-01
  kind: project
  org: Acme
  period_start: 2024-01
  text: Wrote the React front end.
  tags: [react]
  status: done
  visibility: public
"""


class OtherModel(FakeEmbedder):
    """A different model of the same dimension."""

    def info(self):
        return replace(DEFAULT_INFO, model="other/model", revision="abc", dim=self.dim)


@pytest.fixture
def env(empty_db_url, tmp_path: Path):
    directory = tmp_path / "experience"
    directory.mkdir()
    (directory / "items.yaml").write_text(YAML, encoding="utf-8")
    database.upgrade(url=empty_db_url)
    settings = Settings(_env_file=None, database_url=empty_db_url)
    engine = create_engine(empty_db_url)
    yield settings, engine, directory
    engine.dispose()


def load(env, embedder):
    settings, engine, directory = env
    return experience_service.import_experience(
        directory, settings, embedder=embedder, engine=engine
    )


def search(env, embedder):
    settings, engine, _ = env
    return experience_service.search(settings, "Kafka", embedder=embedder, engine=engine)


def state(engine) -> tuple:
    with engine.connect() as conn:
        meta = tuple(conn.execute(text("SELECT model, revision, dim FROM embedding_meta")).one())
        vectors = conn.execute(
            text("SELECT id, embedding::text FROM experience_item ORDER BY id")
        ).all()
        index = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_experience_item_embedding'")
        ).scalar_one()
    return meta, [tuple(v) for v in vectors], index


@pytest.mark.parametrize("other", [FakeEmbedder(dim=384), OtherModel()], ids=["dim", "model"])
def test_a_different_model_gets_no_results_and_cannot_import(env, other):
    load(env, FakeEmbedder())
    before = state(env[1])
    (env[2] / "items.yaml").write_text(YAML.replace("React", "Vue"), encoding="utf-8")

    with pytest.raises(EmbeddingMismatchError, match="embeddings rebuild --confirm"):
        search(env, other)
    with pytest.raises(EmbeddingMismatchError):
        load(env, other)
    with pytest.raises(EmbeddingMismatchError):
        embeddings.ensure_ready(env[1], other)
    assert state(env[1]) == before


def test_rebuild_switches_vectors_index_and_record(env):
    load(env, FakeEmbedder())
    light = FakeEmbedder(dim=384)
    settings, engine, _ = env
    assert embeddings.status(settings, embedder=light, engine=engine).compatible is False

    info, count = embeddings.rebuild(settings, embedder=light, engine=engine)

    assert (info.dim, count) == (384, 2)
    meta, vectors, index = state(engine)
    assert meta[2] == 384
    assert all(len(v.split(",")) == 384 for _, v in vectors)
    assert "vector(384)" in index
    assert [h.id for h in search(env, light)]
    assert embeddings.status(settings, embedder=light, engine=engine).compatible is True
    with pytest.raises(EmbeddingMismatchError):
        search(env, FakeEmbedder())


def test_a_rebuild_that_fails_in_the_write_changes_nothing(env, monkeypatch):
    load(env, FakeEmbedder())
    settings, engine, _ = env
    before = state(engine)

    def boom(*args, **kwargs):
        raise embeddings.RebuildError("stopped half way")

    # after the index is dropped, the vectors replaced and the new index built
    monkeypatch.setattr(embeddings.repo, "set_meta", boom)
    with pytest.raises(embeddings.RebuildError):
        embeddings.rebuild(settings, embedder=FakeEmbedder(dim=384), engine=engine)
    assert state(engine) == before


def test_a_rebuild_whose_embedder_fails_changes_nothing(env):
    class Down(FakeEmbedder):
        def embed(self, texts):
            raise EmbedderServerError("boom", 500)

    load(env, FakeEmbedder())
    settings, engine, _ = env
    before = state(engine)
    with pytest.raises(EmbedderServerError):
        embeddings.rebuild(settings, embedder=Down(dim=384), engine=engine)
    assert state(engine) == before


def test_more_dimensions_than_the_index_takes_is_refused(env):
    load(env, FakeEmbedder())
    settings, engine, _ = env
    before = state(engine)
    with pytest.raises(embeddings.RebuildError, match="at most 2000"):
        embeddings.rebuild(settings, embedder=FakeEmbedder(dim=2001), engine=engine)
    assert state(engine) == before


def test_a_fresh_database_takes_the_first_models_dimension_without_a_rebuild(env):
    light = FakeEmbedder(dim=384)
    assert search(env, light) == []  # nothing stored, nothing to mix

    load(env, light)

    meta, _, index = state(env[1])
    assert meta[2] == 384 and "vector(384)" in index
    assert [h.id for h in search(env, light)]


def _nearest(engine, column: str, query: str) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT id FROM experience_item ORDER BY {column} <=> CAST(:q AS vector), id"),
            {"q": query},
        )
        return [row[0] for row in rows]


def test_upgrading_keeps_existing_vectors_and_their_order_and_can_go_back(empty_db_url):
    database.upgrade(revision="0011", url=empty_db_url)
    engine = create_engine(empty_db_url)
    embedder = FakeEmbedder()
    texts = {f"item-{i}": f"text number {i}" for i in range(8)}
    insert = text(
        "INSERT INTO experience_item (id, kind, text, search_text, content_hash, status,"
        " visibility, embedding) VALUES (:id, 'skill', :text, :text, 'x', 'done', 'public',"
        " CAST(:v AS vector))"
    )
    literal = lambda v: "[" + ",".join(map(repr, v)) + "]"  # noqa: E731
    with engine.begin() as conn:
        for (item_id, body), vector in zip(
            texts.items(), embedder.embed(list(texts.values())), strict=True
        ):
            conn.execute(insert, {"id": item_id, "text": body, "v": literal(vector)})
    query = literal(embedder.embed(["text number 3"])[0])
    before = _nearest(engine, "embedding", query)

    database.upgrade(url=empty_db_url)
    assert _nearest(engine, "embedding::vector(1024)", query) == before
    assert before[0] == "item-3"
    with engine.begin() as conn:
        check_compatible(conn, embedder.info())  # recorded as the default model

    database.downgrade("0011", url=empty_db_url)
    assert _nearest(engine, "embedding", query) == before
    engine.dispose()


def _write_items(directory: Path, count: int) -> None:
    items = []
    for i in range(count):
        word = chr(97 + i // 26) + chr(97 + i % 26)  # digits in the text would need metrics
        items.append(
            f"- id: item-{i:03}\n  kind: skill\n  text: Skill {word}, {'detail ' * 20}\n"
            "  tags: [kafka]\n  status: done\n  visibility: public\n"
        )
    (directory / "items.yaml").write_text("".join(items), encoding="utf-8")


@pytest.mark.parametrize("count", [4, 60])
def test_rebuild_changes_dimension_both_ways_with_many_items(env, count):
    settings, engine, directory = env
    _write_items(directory, count)
    load(env, FakeEmbedder())

    for dim in (384, 1024, 384):
        embeddings.rebuild(settings, embedder=FakeEmbedder(dim=dim), engine=engine)
        meta, vectors, index = state(engine)
        assert meta[2] == dim and f"vector({dim})" in index
        assert [len(v.split(",")) for _, v in vectors] == [dim] * count
        assert search(env, FakeEmbedder(dim=dim))


def test_a_first_import_after_vectors_were_cleared_can_take_another_dimension(env):
    settings, engine, directory = env
    _write_items(directory, 60)
    load(env, FakeEmbedder())
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM experience_item"))

    load(env, FakeEmbedder(dim=384))

    assert state(engine)[0][2] == 384


def test_the_api_answers_503_embedding_mismatch_before_the_model_is_paid(env):
    settings, engine, _ = env
    load(env, FakeEmbedder())
    client = make_client(str(settings.database_url), engine, get_embedder=OtherModel)
    posting = add_posting(engine)

    for url, body in [
        (f"/api/jobs/{posting}/accept-requirements", None),
        (f"/api/jobs/{posting}/jd", {"jd_text": "We need Kafka experience. " * 20}),
    ]:
        method = client.put if body else client.post
        response = method(url, json=body) if body else method(url)
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "embedding_mismatch"
        assert "embeddings rebuild" in response.json()["error"]["message"]


def test_the_mcp_search_tool_reports_the_mismatch_and_returns_nothing(env, tmp_path):
    settings, engine, _ = env
    load(env, FakeEmbedder())
    deps = McpDeps(
        settings=settings, llm_settings=LLMSettings(), provider=None, library=None,
        get_embedder=OtherModel, engine=engine, run_ingest=lambda: None,
        now=lambda: datetime.now(UTC),
    )  # fmt: skip

    async def go():
        async with Client(build_server(deps)) as client:
            return await client.call_tool("search_experience", {"query": "Kafka"})

    result = asyncio.run(go())

    assert result.is_error
    assert "embeddings rebuild" in "".join(getattr(c, "text", "") for c in result.content)


def test_the_cli_search_fails_with_the_rebuild_command(env, monkeypatch):
    settings, _, _ = env
    load(env, FakeEmbedder())
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", str(settings.database_url))
    monkeypatch.setattr(experience_service, "embedder_from_settings", lambda _s: OtherModel())

    result = CliRunner().invoke(app, ["experience", "search", "Kafka"])

    assert result.exit_code == 1
    assert "embeddings rebuild --confirm" in result.output and "kafka-01" not in result.output


class SwappedWhileEmbedding(FakeEmbedder):
    """Restarts as another model of the same dimension during the embed call."""

    swapped = False

    def embed(self, texts):
        self.swapped = True
        return super().embed(texts)

    def info(self):
        info = super().info()
        return replace(info, model="other/model") if self.swapped else info


def test_a_model_swapped_during_a_search_or_an_import_is_refused(env):
    load(env, FakeEmbedder())
    before = state(env[1])
    with pytest.raises(EmbeddingMismatchError, match="changed during the search"):
        search(env, SwappedWhileEmbedding())
    (env[2] / "items.yaml").write_text(YAML.replace("React front", "Vue front"), encoding="utf-8")
    with pytest.raises(experience_service.ExperienceImportError, match="changed during"):
        load(env, SwappedWhileEmbedding())
    assert state(env[1]) == before
