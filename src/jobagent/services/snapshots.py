"""Snapshots: what approval freezes (R10.6, P4-9) and the export of all of them (R10.13, P4-11).

Approving writes ``snapshots/<id>/resume.pdf``, ``resume.docx`` and ``source.json`` under the data
directory, then marks the row approved in one transaction. The database refuses any later change
to the row (migration 0009), and the source record keeps the hashes of the files, of the content
and of every cited experience item and of the job description, so later edits to the experience
database or the posting cannot change what a snapshot says, and a changed file is detectable.

Regenerating always adds a new row; an older snapshot is never replaced.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from jobagent.agents.resume import dump_item
from jobagent.core.experience import ExperienceItem
from jobagent.core.resume import ResumeContent
from jobagent.core.validators import Finding
from jobagent.storage.repos import resume as repo
from jobagent.storage.repos.resume import ResumeRow

SCHEMA_VERSION = 1
LOCK_KEY = 0x6A617373  # advisory lock namespace for snapshot approval
PDF_NAME = "resume.pdf"
DOCX_NAME = "resume.docx"
SOURCE_NAME = "source.json"


class SnapshotError(Exception):
    """A snapshot could not be made, or an existing one does not match its record."""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def item_hash(item: ExperienceItem) -> str:
    canonical = json.dumps(dump_item(item), sort_keys=True, ensure_ascii=False)
    return sha256_hex(canonical.encode())


def snapshot_dir(data_dir: Path, resume_id: int) -> Path:
    return data_dir / "snapshots" / str(int(resume_id))


def build_source_record(
    *,
    resume_id: int,
    posting_id: int,
    content: ResumeContent,
    items: Mapping[str, ExperienceItem],
    jd_text: str | None,
    model: str,
    prompt_label: str,
    findings: Sequence[Finding | Mapping[str, Any]],
    cost_usd: Decimal,
    pdf_sha256: str,
    docx_sha256: str,
    generated_at: datetime,
) -> dict[str, Any]:
    """The record of how a snapshot came to be. It holds hashes and ids, never keys, mail, or
    anything about another posting."""
    cited = content.source_item_ids()
    missing = [i for i in cited if i not in items]
    if missing:
        raise SnapshotError(f"the resume cites items that are not available: {', '.join(missing)}")
    return {
        "schema_version": SCHEMA_VERSION,
        "resume_version_id": resume_id,
        "posting_id": posting_id,
        "generated_at": generated_at.astimezone(UTC).isoformat(),
        "content_sha256": content.content_hash(),
        "pdf_sha256": pdf_sha256,
        "docx_sha256": docx_sha256,
        "jd_sha256": None if jd_text is None else sha256_hex(jd_text.encode()),
        "items": [{"id": i, "sha256": item_hash(items[i])} for i in cited],
        "model": model,
        "prompt_version": prompt_label,
        "validation": [
            f
            if isinstance(f, Mapping)
            else {
                "validator": f.validator,
                "bullet_index": f.bullet_index,
                "level": f.level,
                "message": f.message,
            }
            for f in findings
        ],
        "cost_usd": str(cost_usd),
    }


@dataclass(frozen=True, slots=True)
class Snapshot:
    resume_id: int
    pdf_path: str
    docx_key: str
    pdf_sha256: str
    docx_sha256: str


def _write(path: Path, data: bytes) -> None:
    """Write through a temporary file and rename, so a half-written file is never visible."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def approve_snapshot(
    engine: Engine,
    data_dir: Path,
    *,
    resume_id: int,
    content: ResumeContent,
    pdf: bytes,
    docx: bytes,
    items: Mapping[str, ExperienceItem],
    jd_text: str | None,
    model: str,
    prompt_label: str,
    findings: Sequence[Finding | Mapping[str, Any]],
    cost_usd: Decimal,
    now: datetime | None = None,
) -> Snapshot:
    """Freeze a draft: write its three files, then mark the row approved. Either both happen or
    neither stays: a failure after the files are written removes them again."""
    now = now or datetime.now(UTC)
    # One approval of a given draft at a time (a second caller waits, then finds it approved).
    with engine.connect() as lock:
        lock.execute(text("SELECT pg_advisory_lock(:k, :i)"), {"k": LOCK_KEY, "i": resume_id})
        try:
            return _approve_locked(
                engine,
                data_dir,
                now,
                resume_id,
                content,
                pdf,
                docx,
                items,
                jd_text,
                model,
                prompt_label,
                findings,
                cost_usd,
            )
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k, :i)"), {"k": LOCK_KEY, "i": resume_id})


def _approve_locked(
    engine: Engine, data_dir: Path, now: datetime, resume_id: int, content: ResumeContent,
    pdf: bytes, docx: bytes, items: Mapping[str, ExperienceItem], jd_text: str | None, model: str,
    prompt_label: str, findings: Sequence[Finding | Mapping[str, Any]], cost_usd: Decimal,
) -> Snapshot:  # fmt: skip
    with engine.connect() as conn:
        row = repo.get(conn, resume_id)
    if row is None:
        raise SnapshotError(f"resume version {resume_id} does not exist")
    if row.status != "draft":
        raise SnapshotError(f"resume version {resume_id} is already approved and cannot change")

    pdf_sha, docx_sha = sha256_hex(pdf), sha256_hex(docx)
    record = build_source_record(
        resume_id=resume_id, posting_id=row.posting_id, content=content, items=items,
        jd_text=jd_text, model=model, prompt_label=prompt_label, findings=findings,
        cost_usd=cost_usd, pdf_sha256=pdf_sha, docx_sha256=docx_sha, generated_at=now,
    )  # fmt: skip
    folder = snapshot_dir(data_dir, resume_id)
    # The row is still a draft, so a folder here is left over from a run that died after writing
    # files and before marking the row: it belongs to nobody and is replaced.
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        _write(folder / PDF_NAME, pdf)
        _write(folder / DOCX_NAME, docx)
        _write(folder / SOURCE_NAME, json.dumps(record, indent=2, ensure_ascii=False).encode())
        bullets = [
            {"text": b.text, "source_item_ids": list(b.source_item_ids)} for b in content.bullets()
        ]
        with engine.begin() as conn:
            done = repo.approve(
                conn, resume_id,
                content=content.model_dump(mode="json"), bullets=bullets,
                validation={"findings": record["validation"]}, source_record=record,
                pdf_path=f"snapshots/{resume_id}/{PDF_NAME}",
                docx_key=f"snapshots/{resume_id}/{DOCX_NAME}",
                pdf_sha256=pdf_sha, docx_sha256=docx_sha, cost_usd=cost_usd, approved_at=now,
            )  # fmt: skip
            if not done:
                raise SnapshotError(f"resume version {resume_id} is no longer a draft")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Snapshot(
        resume_id, f"snapshots/{resume_id}/{PDF_NAME}", f"snapshots/{resume_id}/{DOCX_NAME}",
        pdf_sha, docx_sha,
    )  # fmt: skip


def read_verified(data_dir: Path, row: ResumeRow, which: str) -> bytes:
    """The bytes of one snapshot file, checked against the hash recorded at approval. Raises
    ``SnapshotError`` when the file is missing or no longer matches (it was changed on disk)."""
    if row.status != "approved":
        raise SnapshotError("only an approved snapshot has files")
    names = {
        "pdf": (PDF_NAME, row.pdf_sha256),
        "docx": (DOCX_NAME, row.docx_sha256),
        "source": (SOURCE_NAME, None),
    }
    if which not in names:
        raise SnapshotError(f"unknown snapshot file {which!r}")
    name, expected = names[which]
    path = snapshot_dir(data_dir, row.id) / name
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SnapshotError(f"snapshot {row.id}: {name} is missing") from exc
    if which == "source":
        record = row.source_record or {}
        if json.loads(data) != record:
            raise SnapshotError(f"snapshot {row.id}: {name} does not match its record")
    elif sha256_hex(data) != expected:
        raise SnapshotError(f"snapshot {row.id}: {name} was changed after approval")
    return data


# ---- export (P4-11) ------------------------------------------------------------------------


def export_zip(
    engine: Engine, data_dir: Path, *, label: Mapping[int, str] | None = None
) -> Iterator[bytes] | None:
    """Every approved snapshot (PDF, DOCX, source record) as zip chunks, or None when there are
    none. Every file is read and checked against its recorded hash *before* the first chunk is
    returned, so a changed snapshot stops the export (``SnapshotError``) instead of failing after
    a download has started. The archive is spooled to disk past 8 MiB and streamed in pieces."""
    with engine.connect() as conn:
        rows = repo.list_approved(conn)
    if not rows:
        return None
    spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)  # noqa: SIM115 (closed below)
    try:
        with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as archive:
            for row in rows:
                folder = f"{row.id:04d}-{(label or {}).get(row.id, 'resume')}"
                for which, name in (
                    ("pdf", PDF_NAME),
                    ("docx", DOCX_NAME),
                    ("source", SOURCE_NAME),
                ):
                    archive.writestr(f"{folder}/{name}", read_verified(data_dir, row, which))
        spool.seek(0)
    except BaseException:
        spool.close()
        raise
    return _chunks(spool)


def _chunks(spool: Any) -> Iterator[bytes]:
    try:
        while chunk := spool.read(64 * 1024):
            yield chunk
    finally:
        spool.close()


_UNSAFE = re.compile(r"[^\w\-]+", re.UNICODE)


def file_stem(company: str, title: str, approved_on: date) -> str:
    """``Company-Title-2026-12-13``: letters, digits (any script), ``-`` and ``_`` only, so a name
    can never carry a path, a quote, a newline or a shell character."""
    parts = [_UNSAFE.sub("-", p).strip("-_") for p in (company, title)]
    stem = "-".join(p for p in parts if p)[:80].strip("-_") or "resume"
    return f"{stem}-{approved_on.isoformat()}"


def labels(engine: Engine) -> dict[int, str]:
    """Zip folder names for every approved snapshot (company, title and date)."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT r.id, p.company, p.title, r.approved_at FROM resume_version r "
                "JOIN job_posting p ON p.id = r.posting_id WHERE r.status = 'approved'"
            )
        ).all()
    return {r[0]: file_stem(r[1], r[2], r[3].date()) for r in rows}


def get_snapshot(engine: Engine, snapshot_id: int) -> ResumeRow | None:
    """An approved snapshot by id (None for a draft or an unknown id)."""
    with engine.connect() as conn:
        row = repo.get(conn, snapshot_id)
    return row if row is not None and row.status == "approved" else None


def list_snapshots(engine: Engine, posting_id: int) -> list[ResumeRow]:
    with engine.connect() as conn:
        return repo.list_for_posting(conn, posting_id, status="approved")
