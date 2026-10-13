"""Experience import against a real pgvector database (FakeEmbedder, no network)."""

import shutil
from pathlib import Path

import psycopg
import pytest
import yaml
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from jobagent.cli.main import app
from jobagent.retrieval.embedder import EmbedderServerError, FakeEmbedder
from jobagent.services import database
from jobagent.services import experience as svc
from jobagent.settings import Settings
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DEMO_SEED = REPO / "seed" / "demo" / "experience.yaml"
DEMO_COUNT = len(yaml.safe_load(DEMO_SEED.read_text()))


@pytest.fixture
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def exp_dir(tmp_path: Path) -> Path:
    d = tmp_path / "experience"
    d.mkdir()
    shutil.copy(DEMO_SEED, d / "demo.yaml")
    return d


def settings_for(db_url: str, exp_dir: Path) -> Settings:
    return Settings(database_url=db_url, experience_dir=exp_dir)


def run_import(db_url: str, exp_dir: Path, embedder: FakeEmbedder) -> svc.ImportResult:
    return svc.import_experience(exp_dir, settings_for(db_url, exp_dir), embedder=embedder)


def snapshot(db_url: str) -> dict[str, tuple]:
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT id, kind, org, period_start, period_end, text, metrics, tags, status, "
            "visibility, search_text, active, content_hash, embedding::text, updated_at "
            "FROM experience_item ORDER BY id"
        ).fetchall()
    return {row[0]: row for row in rows}


def edit_items(exp_dir: Path, edit) -> None:
    path = exp_dir / "demo.yaml"
    items = yaml.safe_load(path.read_text())
    edit(items)
    path.write_text(yaml.safe_dump(items, allow_unicode=True, sort_keys=False))


def remove_items(exp_dir: Path, *item_ids: str) -> None:
    def drop(items: list) -> None:
        items[:] = [i for i in items if i["id"] not in item_ids]

    edit_items(exp_dir, drop)


def cite(db_url: str, *item_ids: str) -> None:
    with psycopg.connect(db_url) as conn:
        posting = conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual', 'Acme', 'Engineer', 'acme|engineer') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO resume_version (posting_id, career_window, bullets) "
            "VALUES (%s, 'recent_only', %s)",
            (posting, Jsonb([{"text": "A bullet.", "source_item_ids": list(item_ids)}])),
        )


# --- idempotence -----------------------------------------------------------------------------


def test_first_import_adds_every_item_with_vector_and_search_text(db_url, exp_dir):
    fake = FakeEmbedder()

    result = run_import(db_url, exp_dir, fake)

    assert (result.added, result.updated, result.unchanged) == (DEMO_COUNT, 0, 0)
    assert result.embedded == DEMO_COUNT
    assert sum(len(call) for call in fake.calls) == DEMO_COUNT
    rows = snapshot(db_url)
    assert len(rows) == DEMO_COUNT
    assert all(row[13] is not None and row[10] and row[11] for row in rows.values())


def test_importing_twice_gives_identical_rows_and_no_new_vectors(db_url, exp_dir):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    before = snapshot(db_url)
    calls_before = list(fake.calls)

    result = run_import(db_url, exp_dir, fake)

    assert result.unchanged == DEMO_COUNT
    assert (result.added, result.updated, result.deactivated, result.deleted) == (0, 0, 0, 0)
    assert result.embedded == 0
    assert fake.calls == calls_before
    assert snapshot(db_url) == before  # updated_at too: nothing was written


def test_changing_one_text_reembeds_only_that_item(db_url, exp_dir):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    before = snapshot(db_url)
    new_text = "Introduced Kafka to stream shipment status events between services."
    edit_items(
        exp_dir,
        lambda items: next(i for i in items if i["id"] == "dfc-kafka-events").update(
            text=new_text, metrics={}
        ),
    )
    fake.calls.clear()

    result = run_import(db_url, exp_dir, fake)

    assert (result.updated, result.unchanged, result.embedded) == (1, DEMO_COUNT - 1, 1)
    assert fake.calls == [[new_text]]
    after = snapshot(db_url)
    assert after["dfc-kafka-events"][5] == new_text
    assert after["dfc-kafka-events"][13] != before["dfc-kafka-events"][13]
    for item_id in before.keys() - {"dfc-kafka-events"}:
        assert after[item_id] == before[item_id]


def test_changing_only_tags_updates_without_reembedding(db_url, exp_dir):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    before = snapshot(db_url)
    edit_items(
        exp_dir,
        lambda items: next(i for i in items if i["id"] == "skill-python").update(
            tags=["python", "scripting"]
        ),
    )
    fake.calls.clear()

    result = run_import(db_url, exp_dir, fake)

    assert (result.updated, result.embedded) == (1, 0)
    assert fake.calls == []
    after = snapshot(db_url)["skill-python"]
    assert after[7] == ["python", "scripting"]
    assert "scripting" in after[10]
    assert after[13] == before["skill-python"][13]  # vector kept


# --- removal ---------------------------------------------------------------------------------


def test_removed_items_are_deactivated_when_cited_and_deleted_otherwise(db_url, exp_dir):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    cite(db_url, "dfc-kafka-events")
    remove_items(exp_dir, "dfc-kafka-events", "skill-rust")

    result = run_import(db_url, exp_dir, fake)

    assert (result.deactivated, result.deleted) == (1, 1)
    rows = snapshot(db_url)
    assert rows["dfc-kafka-events"][11] is False
    assert "skill-rust" not in rows

    again = run_import(db_url, exp_dir, fake)  # already inactive: not counted again
    assert (again.deactivated, again.deleted, again.unchanged) == (0, 0, DEMO_COUNT - 2)


def test_readded_item_is_reactivated_without_reembedding(db_url, exp_dir):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    cite(db_url, "dfc-kafka-events")
    original = (exp_dir / "demo.yaml").read_text()
    remove_items(exp_dir, "dfc-kafka-events")
    run_import(db_url, exp_dir, fake)
    (exp_dir / "demo.yaml").write_text(original)
    fake.calls.clear()

    result = run_import(db_url, exp_dir, fake)

    assert (result.updated, result.embedded) == (1, 0)
    assert snapshot(db_url)["dfc-kafka-events"][11] is True


# --- failures leave the database untouched -----------------------------------------------------


@pytest.mark.parametrize("name", ["經歷.yaml", "my work.yaml", "Work.yaml"])
def test_bad_file_name_fails_the_import_and_writes_nothing(db_url, exp_dir, name):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    before = snapshot(db_url)
    (exp_dir / name).write_text("- not even read\n")

    with pytest.raises(svc.ExperienceLintError) as exc_info:
        run_import(db_url, exp_dir, fake)

    assert [i.file for i in exc_info.value.issues if i.severity == "error"] == [name]
    assert snapshot(db_url) == before


def test_unparseable_yaml_fails_the_import(db_url, exp_dir):
    (exp_dir / "extra.yaml").write_text("- id: [broken\n")

    with pytest.raises(svc.ExperienceLintError):
        run_import(db_url, exp_dir, FakeEmbedder())
    assert snapshot(db_url) == {}


def test_embedder_failure_rolls_everything_back(db_url, exp_dir):
    run_import(db_url, exp_dir, FakeEmbedder())
    before = snapshot(db_url)
    edit_items(exp_dir, lambda items: items[0].update(text="Changed role description."))
    edit_items(exp_dir, lambda items: items.pop())  # a removal that must not happen either

    class Broken(FakeEmbedder):
        def embed(self, texts):
            raise EmbedderServerError("embedder returned 503: loading", status_code=503)

    with pytest.raises(EmbedderServerError):
        run_import(db_url, exp_dir, Broken())
    assert snapshot(db_url) == before


def test_database_error_is_one_line_without_password(postgres_admin_url, exp_dir):
    url = create_database(postgres_admin_url)  # not migrated: experience_item is missing
    password = make_url(url).password

    with pytest.raises(svc.ExperienceImportError) as exc_info:
        run_import(url, exp_dir, FakeEmbedder())

    message = str(exc_info.value)
    assert "\n" not in message
    assert message.startswith("database error, nothing was imported:")
    assert 'relation "experience_item" does not exist' in message
    assert password and password not in message


# --- search_text is usable ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("FastAPI", "dfc-tracking-api-latency"),
        ("pgvector", "sal-pgvector-search"),
        ("佇列", "dfc-celery-queue"),
        ("非同步佇列", "plh-async-worker"),
        ("Demo Freight", "dfc-kafka-events"),
    ],
)
def test_full_text_search_finds_imported_items(db_url, exp_dir, query, expected):
    from jobagent.retrieval.tokenize import tokenize

    run_import(db_url, exp_dir, FakeEmbedder())
    terms = " & ".join(tokenize(query))
    with psycopg.connect(db_url) as conn:
        ids = {
            r[0]
            for r in conn.execute(
                "SELECT id FROM experience_item "
                "WHERE to_tsvector('simple', search_text) @@ to_tsquery('simple', %s)",
                (terms,),
            )
        }

    assert expected in ids


# --- CLI ---------------------------------------------------------------------------------------


@pytest.fixture
def cli_env(db_url, monkeypatch):
    fake = FakeEmbedder()
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", db_url)
    monkeypatch.setattr(svc, "embedder_from_settings", lambda settings: fake)
    return fake


def test_cli_import_reports_counts_and_is_idempotent(cli_env, exp_dir):
    runner = CliRunner()

    first = runner.invoke(app, ["experience", "import", "--dir", str(exp_dir)])
    second = runner.invoke(app, ["experience", "import", "--dir", str(exp_dir)])

    assert first.exit_code == 0, first.output
    assert first.stdout.strip() == (
        f"added {DEMO_COUNT}, updated 0, unchanged 0, deactivated 0, deleted 0 "
        f"(embedded {DEMO_COUNT})"
    )
    assert second.stdout.strip() == (
        f"added 0, updated 0, unchanged {DEMO_COUNT}, deactivated 0, deleted 0 (embedded 0)"
    )


def test_cli_import_uses_experience_dir_setting(cli_env, exp_dir, monkeypatch):
    monkeypatch.setenv("JOBAGENT_EXPERIENCE_DIR", str(exp_dir))

    result = CliRunner().invoke(app, ["experience", "import"])

    assert result.exit_code == 0, result.output
    assert result.stdout.startswith(f"added {DEMO_COUNT},")


def test_cli_import_lists_lint_errors_and_fails(cli_env, exp_dir):
    (exp_dir / "Bad Name.yaml").write_text("- x\n")

    result = CliRunner().invoke(app, ["experience", "import", "--dir", str(exp_dir)])

    assert result.exit_code == 1
    assert "error: Bad Name.yaml: invalid file name" in result.stderr
    assert result.stderr.strip().endswith("Error: 1 lint error(s); nothing was imported")
    assert cli_env.calls == []


def test_cli_import_embedder_failure_is_one_line(db_url, exp_dir, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", db_url)

    class Broken(FakeEmbedder):
        def embed(self, texts):
            raise EmbedderServerError("embedder returned 503: loading", status_code=503)

    monkeypatch.setattr(svc, "embedder_from_settings", lambda settings: Broken())

    result = CliRunner().invoke(app, ["experience", "import", "--dir", str(exp_dir)])

    assert result.exit_code == 1
    assert result.stderr.strip() == (
        "Error: embedder: embedder returned 503: loading; nothing was imported"
    )


def test_cli_import_without_embedder_url_fails_clearly(db_url, exp_dir, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATABASE_URL", db_url)
    monkeypatch.delenv("JOBAGENT_EMBEDDER_URL", raising=False)

    result = CliRunner().invoke(app, ["experience", "import", "--dir", str(exp_dir)])

    assert result.exit_code == 1
    assert "JOBAGENT_EMBEDDER_URL is not set" in result.stderr


# --- Task 10b ----------------------------------------------------------------------------------


def test_embedding_runs_outside_any_transaction(db_url, exp_dir):
    run_import(db_url, exp_dir, FakeEmbedder())
    edit_items(exp_dir, lambda items: items[0].update(text="Changed role description."))
    observed = []

    class LockProbe(FakeEmbedder):
        def embed(self, texts):
            # Any open import transaction would hold a lock on the table and block this.
            with psycopg.connect(db_url) as other:
                other.execute("SET lock_timeout = '500ms'")
                other.execute("LOCK TABLE experience_item IN ACCESS EXCLUSIVE MODE")
                observed.append("locked")
            return super().embed(texts)

    result = run_import(db_url, exp_dir, LockProbe())

    assert observed == ["locked"]
    assert result.embedded == 1


def test_concurrent_change_during_embedding_aborts_the_import(db_url, exp_dir):
    run_import(db_url, exp_dir, FakeEmbedder())
    edit_items(exp_dir, lambda items: items[0].update(text="Changed role description."))

    class Meddler(FakeEmbedder):
        def embed(self, texts):
            with psycopg.connect(db_url) as other:
                other.execute(
                    "UPDATE experience_item SET content_hash = 'meddled' WHERE id = 'skill-sql'"
                )
            return super().embed(texts)

    with pytest.raises(svc.ExperienceImportError, match="changed during the import"):
        run_import(db_url, exp_dir, Meddler())
    rows = snapshot(db_url)
    assert rows["skill-sql"][12] == "meddled"  # only the concurrent change is there
    assert rows["dfc-role-backend"][5] != "Changed role description."


def _cite_from_assessment(db_url: str, item_id: str) -> None:
    with psycopg.connect(db_url) as conn:
        posting = conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual', 'Acme', 'Engineer', 'acme|engineer') RETURNING id"
        ).fetchone()[0]
        requirement = conn.execute(
            "INSERT INTO job_requirement (posting_id, text, source_span, type, category) "
            "VALUES (%s, 'Kafka', 'Kafka', 'hard', 'framework') RETURNING id",
            (posting,),
        ).fetchone()[0]
        assessment = conn.execute(
            "INSERT INTO fit_assessment (posting_id, overall_score, recommendation, "
            "recruiter_summary, career_window, recent_years, total_years, model, "
            "prompt_version) VALUES (%s, 70, 'apply', 's', 'recent_only', 2, 5, 'm', 'p') "
            "RETURNING id",
            (posting,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO requirement_match (assessment_id, requirement_id, verdict, "
            "evidence_item_ids, reason) VALUES (%s, %s, 'met', %s, 'r')",
            (assessment, requirement, [item_id]),
        )


def _cite_from_screening(db_url: str, item_id: str) -> None:
    with psycopg.connect(db_url) as conn:
        posting = conn.execute(
            "INSERT INTO job_posting (source, company, title, dedupe_key) "
            "VALUES ('manual', 'Beta', 'Engineer', 'beta|engineer') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO job_screening (posting_id, score, hard_filter_passed, "
            "matched_item_ids, screen_version) VALUES (%s, 50, true, %s, 's1')",
            (posting, [item_id]),
        )


@pytest.mark.parametrize("cite_with", [_cite_from_assessment, _cite_from_screening])
def test_items_cited_by_assessments_or_screenings_are_only_deactivated(db_url, exp_dir, cite_with):
    run_import(db_url, exp_dir, FakeEmbedder())
    cite_with(db_url, "dfc-kafka-events")
    remove_items(exp_dir, "dfc-kafka-events", "skill-rust")

    result = run_import(db_url, exp_dir, FakeEmbedder())

    assert (result.deactivated, result.deleted) == (1, 1)
    rows = snapshot(db_url)
    assert rows["dfc-kafka-events"][11] is False
    assert "skill-rust" not in rows


def test_tokenizer_change_updates_every_row_without_reembedding(db_url, exp_dir):
    fake = FakeEmbedder()
    run_import(db_url, exp_dir, fake)
    vectors = {item_id: row[13] for item_id, row in snapshot(db_url).items()}
    # What rows imported with the old dictionary look like: different search_text and hash.
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE experience_item SET search_text = 'old tokens', content_hash = 'old'")
    fake.calls.clear()

    result = run_import(db_url, exp_dir, fake)

    assert (result.updated, result.unchanged, result.embedded) == (DEMO_COUNT, 0, 0)
    assert fake.calls == []
    rows = snapshot(db_url)
    assert {item_id: row[13] for item_id, row in rows.items()} == vectors
    assert all(row[10] != "old tokens" for row in rows.values())


def test_full_text_query_for_csharp_does_not_match_cpp_or_c(db_url, tmp_path):
    from jobagent.retrieval.tokenize import tokenize

    d = tmp_path / "langs"
    d.mkdir()
    (d / "langs.yaml").write_text(
        "- {id: lang-csharp, kind: skill, text: Build services in C# on .NET., tags: [csharp]}\n"
        "- {id: lang-cpp, kind: skill, text: Wrote C++ trading engines., tags: [cpp]}\n"
        "- {id: lang-c, kind: skill, text: Wrote C firmware drivers., tags: [embedded]}\n"
    )
    svc.import_experience(d, settings_for(db_url, d), embedder=FakeEmbedder())

    def matches(query: str) -> set[str]:
        terms = " | ".join(tokenize(query))
        with psycopg.connect(db_url) as conn:
            return {
                r[0]
                for r in conn.execute(
                    "SELECT id FROM experience_item "
                    "WHERE to_tsvector('simple', search_text) @@ to_tsquery('simple', %s)",
                    (terms,),
                )
            }

    assert matches("C#") == {"lang-csharp"}
    assert matches("C++") == {"lang-cpp"}
    assert matches(".NET") == {"lang-csharp"}


# --- Task 10c ----------------------------------------------------------------------------------


def test_full_width_query_for_csharp_does_not_match_cpp_or_c(db_url, tmp_path):
    from jobagent.retrieval.tokenize import tokenize

    d = tmp_path / "langs"
    d.mkdir()
    (d / "langs.yaml").write_text(
        "- {id: lang-csharp, kind: skill, text: 'Built Ｃ＃ services.', tags: [csharp]}\n"
        "- {id: lang-cpp, kind: skill, text: Wrote C++ trading engines., tags: [cpp]}\n"
        "- {id: lang-c, kind: skill, text: Wrote C firmware drivers., tags: [embedded]}\n"
    )
    svc.import_experience(d, settings_for(db_url, d), embedder=FakeEmbedder())

    def matches(query: str) -> set[str]:
        terms = " | ".join(tokenize(query))
        with psycopg.connect(db_url) as conn:
            return {
                r[0]
                for r in conn.execute(
                    "SELECT id FROM experience_item "
                    "WHERE to_tsvector('simple', search_text) @@ to_tsquery('simple', %s)",
                    (terms,),
                )
            }

    for query in ("C＃", "Ｃ＃", "Ｃ#", "C#"):
        assert matches(query) == {"lang-csharp"}, query
    assert matches("ｃ＋＋") == {"lang-cpp"}


def test_import_fails_fast_while_another_import_holds_the_lock(db_url, exp_dir):
    from jobagent.storage.repos.experience import IMPORT_LOCK_KEY

    with psycopg.connect(db_url) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (IMPORT_LOCK_KEY,))
        with pytest.raises(svc.ExperienceImportError) as exc_info:
            run_import(db_url, exp_dir, FakeEmbedder())
        holder.execute("SELECT pg_advisory_unlock(%s)", (IMPORT_LOCK_KEY,))

    message = str(exc_info.value)
    assert message.startswith("another experience import is running")
    assert "\n" not in message
    assert snapshot(db_url) == {}
    assert run_import(db_url, exp_dir, FakeEmbedder()).added == DEMO_COUNT  # lock released


@pytest.mark.parametrize("round_", range(4))
def test_two_concurrent_imports_one_succeeds_the_other_fails_clearly(db_url, exp_dir, round_):
    import threading

    barrier = threading.Barrier(2)

    class Synchronized(FakeEmbedder):
        def embed(self, texts):
            barrier.wait(timeout=10)  # both imports computed their plan from the same state
            return super().embed(texts)

    outcomes: list[object] = []

    def run() -> None:
        try:
            outcomes.append(run_import(db_url, exp_dir, Synchronized()))
        except svc.ExperienceImportError as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    successes = [o for o in outcomes if isinstance(o, svc.ImportResult)]
    failures = [o for o in outcomes if isinstance(o, svc.ExperienceImportError)]
    assert len(successes) == 1 and len(failures) == 1
    assert successes[0].added == DEMO_COUNT
    assert str(failures[0]).startswith(
        ("another experience import is running", "experience items changed during the import")
    )
    assert len(snapshot(db_url)) == DEMO_COUNT
