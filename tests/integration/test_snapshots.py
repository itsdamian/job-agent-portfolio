"""Snapshots (P4-9) and the zip export (P4-11): files, hashes and the row agree and stay so."""

import io
import json
import zipfile
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from jobagent.core.experience import ExperienceItem
from jobagent.core.resume import ResumeBullet, ResumeContent, ResumeEntry
from jobagent.core.validators import Finding
from jobagent.render.docx import render_docx
from jobagent.services import database
from jobagent.services.snapshots import (
    SnapshotError,
    approve_snapshot,
    export_zip,
    item_hash,
    read_verified,
    sha256_hex,
    snapshot_dir,
)
from jobagent.storage.db import make_engine
from jobagent.storage.repos import resume as repo
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
ITEM = ExperienceItem(
    id="acme-import",
    kind="achievement",
    org="Acme",
    period_start="2021-01",
    text="Cut import time from 40 to 12 minutes.",
    tags=["python"],
    metrics={"m": [40, 12]},
)
CONTENT = ResumeContent(
    name="Ada Lovelace",
    experience=(
        ResumeEntry(
            title="Engineer",
            bullets=(
                ResumeBullet(
                    text="Cut the import from 40 to 12 minutes", source_item_ids=("acme-import",)
                ),
            ),
        ),
    ),
)
PDF = b"%PDF-1.7 fake pdf bytes"


@pytest.fixture(scope="module")
def db_url(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE resume_version DISABLE TRIGGER USER"))
        conn.execute(text("TRUNCATE job_posting CASCADE"))
        conn.execute(text("ALTER TABLE resume_version ENABLE TRIGGER USER"))
    engine.dispose()


@pytest.fixture
def posting(engine):
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO job_posting (source, company, title, dedupe_key, jd_text) "
                "VALUES ('manual','Initech','Backend','i|b','the full job text') RETURNING id"
            )
        ).scalar_one()


def new_draft(engine, posting):
    with engine.begin() as conn:
        return repo.create_draft(conn, posting_id=posting, career_window="recent_only")


def approve(engine, tmp_path, rid, **kw):
    args = dict(
        resume_id=rid,
        content=CONTENT,
        pdf=PDF,
        docx=render_docx(CONTENT),
        items={"acme-import": ITEM},
        jd_text="the full job text",
        model="claude-sonnet-5-5",
        prompt_label="resume_draft.md@abc",
        findings=[Finding("claim_supported", None, "warn", "note")],
        cost_usd=Decimal("0.42"),
        now=NOW,
    )
    args.update(kw)
    return approve_snapshot(engine, tmp_path, **args)


def test_approval_writes_three_files_and_a_row_whose_hashes_match(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    snap = approve(engine, tmp_path, rid)

    folder = snapshot_dir(tmp_path, rid)
    assert sorted(p.name for p in folder.iterdir()) == ["resume.docx", "resume.pdf", "source.json"]
    with engine.connect() as conn:
        row = repo.get(conn, rid)
    assert row.status == "approved" and row.approved_at == NOW
    assert row.pdf_sha256 == sha256_hex((folder / "resume.pdf").read_bytes()) == snap.pdf_sha256
    assert row.docx_sha256 == sha256_hex((folder / "resume.docx").read_bytes())
    assert row.pdf_path == f"snapshots/{rid}/resume.pdf" and row.cost_usd == Decimal("0.42")
    assert json.loads((folder / "source.json").read_text()) == row.source_record


def test_the_source_record_has_what_the_spec_lists_and_nothing_secret(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    approve(engine, tmp_path, rid)
    with engine.connect() as conn:
        record = repo.get(conn, rid).source_record
    assert record["items"] == [{"id": "acme-import", "sha256": item_hash(ITEM)}]
    assert record["jd_sha256"] == sha256_hex(b"the full job text")
    assert (
        record["model"] == "claude-sonnet-5-5" and record["prompt_version"] == "resume_draft.md@abc"
    )
    assert record["validation"][0]["validator"] == "claim_supported"
    assert record["content_sha256"] == CONTENT.content_hash() and record["posting_id"] == posting
    assert {"generated_at", "cost_usd", "pdf_sha256", "docx_sha256"} <= set(record)
    blob = json.dumps(record).lower()
    assert "api_key" not in blob and "token" not in blob and "initech" not in blob  # no other data


def test_the_item_hash_changes_when_the_item_changes(engine):
    changed = ITEM.model_copy(update={"text": "Cut import time from 40 to 3 minutes."})
    assert item_hash(ITEM) != item_hash(changed)


def test_regenerating_adds_a_new_snapshot_and_keeps_the_old_one(engine, posting, tmp_path):
    first = new_draft(engine, posting)
    approve(engine, tmp_path, first)
    before = (snapshot_dir(tmp_path, first) / "resume.pdf").read_bytes()
    second = new_draft(engine, posting)
    approve(engine, tmp_path, second, pdf=b"%PDF-1.7 a different resume")

    assert first != second
    assert (snapshot_dir(tmp_path, first) / "resume.pdf").read_bytes() == before
    with engine.connect() as conn:
        rows = repo.list_for_posting(conn, posting, status="approved")
    assert {r.id for r in rows} == {first, second}


def test_an_approved_snapshot_cannot_be_approved_again_or_overwritten(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    approve(engine, tmp_path, rid)
    with pytest.raises(SnapshotError, match="already approved"):
        approve(engine, tmp_path, rid, pdf=b"%PDF-1.7 tampered")
    assert (snapshot_dir(tmp_path, rid) / "resume.pdf").read_bytes() == PDF


def test_a_failure_after_the_files_are_written_leaves_no_files_and_a_draft(
    engine, posting, tmp_path
):
    rid = new_draft(engine, posting)
    with engine.begin() as conn:  # a row the final UPDATE will reject
        conn.execute(text("ALTER TABLE resume_version ADD CONSTRAINT boom CHECK (cost_usd < 1)"))
    try:
        with pytest.raises(DBAPIError):
            approve(engine, tmp_path, rid, cost_usd=Decimal("5"))
    finally:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE resume_version DROP CONSTRAINT boom"))
    assert not snapshot_dir(tmp_path, rid).exists()
    with engine.connect() as conn:
        assert repo.get(conn, rid).status == "draft"


def test_a_source_that_is_not_available_cannot_be_approved(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    with pytest.raises(SnapshotError, match="not available"):
        approve(engine, tmp_path, rid, items={})
    assert not snapshot_dir(tmp_path, rid).exists()


def test_the_database_still_refuses_to_change_the_snapshot_row(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    approve(engine, tmp_path, rid)
    with pytest.raises(DBAPIError), engine.begin() as conn:
        conn.execute(text("UPDATE resume_version SET pdf_sha256 = 'x' WHERE id = :i"), {"i": rid})


def test_reading_a_file_checks_it_against_the_recorded_hash(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    approve(engine, tmp_path, rid)
    with engine.connect() as conn:
        row = repo.get(conn, rid)
    assert read_verified(tmp_path, row, "pdf") == PDF
    assert json.loads(read_verified(tmp_path, row, "source")) == row.source_record

    (snapshot_dir(tmp_path, rid) / "resume.pdf").write_bytes(b"%PDF-1.7 changed on disk")
    with pytest.raises(SnapshotError, match="changed after approval"):
        read_verified(tmp_path, row, "pdf")
    (snapshot_dir(tmp_path, rid) / "resume.docx").unlink()
    with pytest.raises(SnapshotError, match="missing"):
        read_verified(tmp_path, row, "docx")


def test_a_draft_has_no_files_to_read(engine, posting, tmp_path):
    rid = new_draft(engine, posting)
    with engine.connect() as conn:
        row = repo.get(conn, rid)
    with pytest.raises(SnapshotError, match="only an approved"):
        read_verified(tmp_path, row, "pdf")


# ---- export -------------------------------------------------------------------------------------


def test_with_no_snapshots_the_export_is_empty(engine, tmp_path):
    assert export_zip(engine, tmp_path) is None


def test_the_export_holds_every_snapshot_and_matches_the_database(engine, posting, tmp_path):
    ids = []
    for n in range(3):
        rid = new_draft(engine, posting)
        approve(engine, tmp_path, rid, pdf=f"%PDF-1.7 version {n}".encode())
        ids.append(rid)
    new_draft(engine, posting)  # a draft is not exported

    chunks = export_zip(engine, tmp_path, label={ids[0]: "Initech-Backend"})
    data = b"".join(chunks)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        names = z.namelist()
        assert len(names) == 9
        with engine.connect() as conn:
            for rid in ids:
                row = repo.get(conn, rid)
                folder = next(n.split("/")[0] for n in names if n.startswith(f"{rid:04d}-"))
                assert sha256_hex(z.read(f"{folder}/resume.pdf")) == row.pdf_sha256
                assert sha256_hex(z.read(f"{folder}/resume.docx")) == row.docx_sha256
                assert json.loads(z.read(f"{folder}/source.json")) == row.source_record
    assert any(n.startswith(f"{ids[0]:04d}-Initech-Backend/") for n in names)


def test_a_snapshot_changed_on_disk_stops_the_export_before_any_byte_is_sent(
    engine, posting, tmp_path
):
    first, second = new_draft(engine, posting), new_draft(engine, posting)
    approve(engine, tmp_path, first)
    approve(engine, tmp_path, second)
    (snapshot_dir(tmp_path, second) / "resume.pdf").write_bytes(b"%PDF-1.7 tampered")
    with pytest.raises(SnapshotError, match="changed after approval"):
        export_zip(engine, tmp_path)


def test_an_existing_snapshot_folder_of_an_approved_row_is_never_replaced(
    engine, posting, tmp_path
):
    rid = new_draft(engine, posting)
    approve(engine, tmp_path, rid)
    with pytest.raises(SnapshotError):
        approve(engine, tmp_path, rid)
    assert (snapshot_dir(tmp_path, rid) / "resume.pdf").read_bytes() == PDF
