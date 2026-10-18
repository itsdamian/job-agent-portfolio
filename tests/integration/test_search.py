"""Hybrid search on the demo seed in a real pgvector database (FakeEmbedder, no network)."""

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.retrieval.embedder import FakeEmbedder
from jobagent.retrieval.search import PER_ROUTE, search_experience
from jobagent.services import database
from jobagent.services import experience as svc
from jobagent.settings import Settings
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
ITEMS = {i["id"]: i for i in yaml.safe_load(DEMO_SEED.read_text())}


class AliasEmbedder(FakeEmbedder):
    """FakeEmbedder that maps chosen queries onto an item's text, so that item is the exact
    nearest neighbour in the vector route while the words share nothing with it."""

    def __init__(self, aliases: dict[str, str]) -> None:
        super().__init__()
        self.aliases = aliases

    def embed(self, texts):
        return super().embed([self.aliases.get(t, t) for t in texts])


@pytest.fixture(scope="module")
def seeded_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    svc.import_experience(DEMO_SEED, Settings(database_url=url), embedder=FakeEmbedder())
    return url


@pytest.fixture
def conn(seeded_url):
    engine = make_engine(seeded_url)
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()
    engine.dispose()


def search(conn, query, embedder=None, **kwargs):
    return search_experience(conn, embedder or FakeEmbedder(), query, **kwargs)


def test_both_routes_feed_the_fusion(conn):
    # "zzqx" matches no word, so only the vector route can find skill-python;
    # "Kafka" is found lexically.
    embedder = AliasEmbedder({"Kafka zzqx": ITEMS["skill-python"]["text"]})

    hits = search(conn, "Kafka zzqx", embedder, k=40)
    by_id = {h.id: h for h in hits}

    assert by_id["skill-python"].vector_rank == 1
    assert by_id["skill-python"].lexical_rank is None
    lexical = [h for h in hits if h.lexical_rank is not None]
    assert lexical and all("kafka" in " ".join(h.tags + (h.text.lower(),)) for h in lexical)
    assert any(h.lexical_rank and h.vector_rank for h in hits)  # some items in both routes


def test_item_in_both_routes_outranks_single_route_items(conn):
    target = "dfc-kafka-events"
    embedder = AliasEmbedder({"Kafka": ITEMS[target]["text"]})

    hits = search(conn, "Kafka", embedder, k=5)

    assert hits[0].id == target
    assert hits[0].lexical_rank is not None and hits[0].vector_rank == 1
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_results_carry_item_fields(conn):
    [hit] = search(conn, "Kafka", AliasEmbedder({"Kafka": ITEMS["dfc-kafka-events"]["text"]}), k=1)

    assert hit.id == "dfc-kafka-events"
    assert hit.kind == "achievement"
    assert hit.org == "Demo Freight Co."
    assert "kafka" in hit.tags
    assert hit.text == ITEMS["dfc-kafka-events"]["text"]


def test_hits_carry_the_cosine_similarity_of_the_query(conn):
    target = "dfc-kafka-events"
    embedder = AliasEmbedder({"Kafka": ITEMS[target]["text"]})

    hits = search(conn, "Kafka", embedder, k=10)
    by_id = {h.id: h for h in hits}

    assert by_id[target].similarity == pytest.approx(1.0, abs=1e-6)  # the query is its text
    assert all(h.similarity is not None and -1.0 <= h.similarity <= 1.0 for h in hits)
    others = [h.similarity for h in hits if h.id != target]
    assert others and max(others) < by_id[target].similarity


def test_similarity_differs_between_queries_that_get_the_same_ranks(conn):
    # the point of the field: two queries both fill k hits, but one is far from every item
    near = search(conn, "Kafka", AliasEmbedder({"Kafka": ITEMS["dfc-kafka-events"]["text"]}), k=5)
    far = search(conn, "Kafka", k=5)  # FakeEmbedder: unrelated vector

    assert len(near) == len(far) == 5
    assert max(h.similarity for h in near) > max(h.similarity for h in far) + 0.5


def test_private_items_hidden_unless_requested(conn):
    query = "performance rating review"
    embedder = AliasEmbedder({query: ITEMS["sal-private-review"]["text"]})

    public = search(conn, query, embedder, k=40)
    private = search(conn, query, embedder, k=40, include_private=True)

    assert all(h.visibility == "public" for h in public)
    assert "sal-private-review" not in {h.id for h in public}
    assert private[0].id == "sal-private-review"


def test_demo_mode_forces_private_items_off(seeded_url):
    query = "performance rating review"
    embedder = AliasEmbedder({query: ITEMS["sal-private-review"]["text"]})
    demo = Settings(database_url=seeded_url, demo_mode=True)
    normal = Settings(database_url=seeded_url)

    hidden = svc.search(demo, query, k=40, include_private=True, embedder=embedder)
    shown = svc.search(normal, query, k=40, include_private=True, embedder=embedder)

    assert "sal-private-review" not in {h.id for h in hidden}
    assert "sal-private-review" in {h.id for h in shown}


def test_inactive_items_never_appear(conn):
    from sqlalchemy import text

    conn.execute(text("UPDATE experience_item SET active = false WHERE id = 'dfc-kafka-events'"))
    embedder = AliasEmbedder({"Kafka": ITEMS["dfc-kafka-events"]["text"]})

    hits = search(conn, "Kafka", embedder, k=40)

    assert "dfc-kafka-events" not in {h.id for h in hits}


@pytest.mark.parametrize("tags", [["react"], ["React"], ["react", "kafka"]])
def test_tag_filter_keeps_items_sharing_a_tag(conn, tags):
    wanted = {t.lower() for t in tags}

    hits = search(conn, "dashboard service", k=40, tags=tags)

    assert hits
    assert all(wanted & {t.lower() for t in h.tags} for h in hits)


def test_tag_filter_with_unknown_tag_returns_nothing(conn):
    assert search(conn, "Kafka", k=10, tags=["cobol"]) == []


def test_k_limits_results_and_each_route_is_capped(conn):
    hits = search(conn, "Python PostgreSQL React Kafka Docker", k=100)

    assert len(hits) <= 2 * PER_ROUTE
    assert all(h.lexical_rank is None or h.lexical_rank <= PER_ROUTE for h in hits)
    assert all(h.vector_rank is None or h.vector_rank <= PER_ROUTE for h in hits)
    assert len(search(conn, "Kafka", k=3)) == 3


def test_query_without_word_tokens_uses_vector_route_only(conn):
    hits = search(conn, "!!! ???", k=5)

    assert len(hits) == 5
    assert all(h.lexical_rank is None and h.vector_rank for h in hits)


def test_lexical_or_semantics_finds_items_matching_any_token(conn):
    hits = search(conn, "Kafka Terraform", k=40)
    lexical = {h.id for h in hits if h.lexical_rank}

    assert {"dfc-kafka-events", "plh-terraform"} <= lexical


def test_chinese_query_matches_lexically(conn):
    hits = search(conn, "非同步佇列", k=10)
    lexical = {h.id for h in hits if h.lexical_rank}

    assert {"dfc-celery-queue", "plh-async-worker"} <= lexical


@pytest.mark.parametrize(("query", "k"), [("", 5), ("   ", 5), ("Kafka", 0), ("Kafka", 101)])
def test_invalid_arguments(conn, query, k):
    with pytest.raises(ValueError):
        search(conn, query, k=k)


def test_query_text_is_bound_not_interpolated(conn):
    from sqlalchemy import text

    hits = search(conn, "kafka'); DROP TABLE experience_item; --", k=3)

    assert hits
    count = conn.execute(text("SELECT count(*) FROM experience_item")).scalar_one()
    assert count == len(ITEMS)


# --- CLI ---------------------------------------------------------------------------------------


def test_cli_search_prints_ranked_hits(seeded_url, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", seeded_url)
    embedder = AliasEmbedder({"Kafka": ITEMS["dfc-kafka-events"]["text"]})
    monkeypatch.setattr(svc, "embedder_from_settings", lambda settings: embedder)

    result = CliRunner().invoke(app, ["experience", "search", "Kafka", "--k", "3"])

    assert result.exit_code == 0, result.output
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[0].startswith(" 1. ")
    assert "dfc-kafka-events  [lexical #" in lines[0]
    assert "vector #1]" in lines[0]


def test_cli_search_tag_filter_and_no_results(seeded_url, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", seeded_url)
    monkeypatch.setattr(svc, "embedder_from_settings", lambda settings: FakeEmbedder())

    result = CliRunner().invoke(app, ["experience", "search", "Kafka", "--tag", "cobol"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "no results"


def test_cli_search_rejects_bad_k(seeded_url, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", seeded_url)

    result = CliRunner().invoke(app, ["experience", "search", "Kafka", "--k", "0"])

    assert result.exit_code == 2


def test_compound_query_matches_items_that_share_a_part(conn):
    # The seed says 非同步佇列, never 訊息佇列; the query's parts (佇列) still match lexically.
    hits = search(conn, "訊息佇列 後端", k=10)
    lexical = {h.id for h in hits if h.lexical_rank}

    assert {"dfc-celery-queue", "plh-async-worker"} <= lexical


# --- Task 11 review: stop words and ranking by distinct matches ----------------------------------


@pytest.mark.parametrize("query", ["and", "with", "the", "and with the of"])
def test_stop_word_only_queries_have_no_lexical_matches(conn, query):
    hits = search(conn, query, k=40)

    assert all(h.lexical_rank is None for h in hits)


def test_long_english_sentence_matches_far_fewer_items_lexically(conn):
    from sqlalchemy import text

    total = conn.execute(text("SELECT count(*) FROM experience_item")).scalar_one()
    hits = search(conn, "mentoring junior engineers and code review", k=100)
    lexical = [h for h in hits if h.lexical_rank]

    # Before stop words were removed, "and" alone matched 23 of 38 public items.
    assert len(lexical) <= total // 4, [h.id for h in lexical]


def test_items_matching_more_distinct_terms_rank_first_lexically(conn):
    hits = search(conn, "Kafka and PostgreSQL", k=40)
    lexical = sorted((h for h in hits if h.lexical_rank), key=lambda h: h.lexical_rank)

    # plh-kafka-outbox mentions both Kafka and PostgreSQL; it must lead the lexical route.
    assert lexical[0].id == "plh-kafka-outbox"
    both = {"plh-kafka-outbox"}
    first_single = next(i for i, h in enumerate(lexical) if h.id not in both)
    assert all(h.id in both for h in lexical[:first_single])


def test_distinct_matches_beat_repeated_matches(postgres_admin_url, tmp_path):
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    d = tmp_path / "exp"
    d.mkdir()
    (d / "items.yaml").write_text(
        "- {id: rep-kafka, kind: skill, text: 'Kafka Kafka Kafka Kafka Kafka Kafka cluster.', "
        "tags: [kafka]}\n"
        "- {id: kafka-redis, kind: skill, text: 'Kafka consumers cache results in Redis.', "
        "tags: [kafka, redis]}\n"
    )
    svc.import_experience(d, Settings(database_url=url, experience_dir=d), embedder=FakeEmbedder())
    engine = make_engine(url)
    try:
        with engine.begin() as connection:
            hits = search(connection, "Kafka Redis", k=5)
    finally:
        engine.dispose()

    lexical = sorted((h for h in hits if h.lexical_rank), key=lambda h: h.lexical_rank)
    assert [h.id for h in lexical] == ["kafka-redis", "rep-kafka"]


# --- Task 11b: English plurals ---------------------------------------------------------------


def lexical_ids(conn, query):
    return {h.id for h in search(conn, query, k=100) if h.lexical_rank}


def test_plural_query_finds_singular_text(conn):
    # skill-messaging says "task queues"; dfc-celery-queue is tagged async-queue.
    assert {"skill-messaging", "dfc-celery-queue"} <= lexical_ids(conn, "queues")


def test_singular_query_finds_plural_text(conn):
    assert "skill-messaging" in lexical_ids(conn, "queue")


def test_mentoring_junior_engineers_finds_engineer_items(conn):
    # The seed says "Backend engineer ..."; before plural reduction "engineers" matched none.
    assert "dfc-role-backend" in lexical_ids(conn, "mentoring junior engineers")


def test_uppercase_it_is_searchable(conn):
    from sqlalchemy import text

    from jobagent.retrieval.tokenize import search_text

    conn.execute(
        text("UPDATE experience_item SET search_text = :t WHERE id = 'skill-docker'"),
        {"t": search_text("Ran the IT support desk")},
    )

    assert "skill-docker" in lexical_ids(conn, "IT support")
    # lower-case "it" is a stop word: only "support" is left, which still matches, but
    # the query "it" alone matches nothing
    assert lexical_ids(conn, "it") == set()
    assert "skill-docker" in lexical_ids(conn, "IT")
