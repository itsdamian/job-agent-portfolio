"""Generate, review and approve a tailored one-page resume for a posting (P4-10, R10.4, R10.5).

``generate_resume`` starts the graph and stops it at the human step. ``act_on_resume`` carries the
person's answer (approve, edit, rewrite) into the same paused run, possibly from another process,
because the graph's state lives in Postgres. Approval renders the final PDF and DOCX from the
approved content and freezes them as a snapshot (``services.snapshots``).

Nothing here is approved by the model: a run only ends ``approved`` when a person says approve, and
only content that passed every validator and fits the page can be approved.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from jobagent.agents.resume import (
    PROMPT_NAME,
    ResumeDeps,
    answer_command,
    build_resume_graph,
    initial_state,
    postgres_checkpointer,
    read_state,
)
from jobagent.core.experience import ExperienceItem
from jobagent.core.requirements import terms_in
from jobagent.core.resume import ResumeContent, ResumeEntry
from jobagent.llm.base import LLMError, LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.llm.recording import for_posting
from jobagent.render.docx import render_docx
from jobagent.render.typst import RenderError, render_pdf
from jobagent.services.resume_validation import build_validator
from jobagent.services.snapshots import Snapshot, SnapshotError, approve_snapshot
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.repos import experience as experience_repo
from jobagent.storage.repos import fit as fit_repo
from jobagent.storage.repos import jd as jd_repo
from jobagent.storage.repos import llm_call as llm_call_repo
from jobagent.storage.repos import resume as repo

DEMO_PROFILE = Path("seed/demo/profile.yaml")


class ResumeError(Exception):
    """A resume could not be generated or acted on; the message says what to do."""


# What a caller (the CLI, the API) reports to the person instead of crashing.
HANDLED_ERRORS: tuple[type[Exception], ...] = (ResumeError, SnapshotError, LLMError)


class PostingNotFoundError(ResumeError, LookupError):
    pass


class NoAssessmentError(ResumeError):
    """The posting has no fit assessment yet, so there is no gap matrix to tailor the resume to."""


class ProfileError(ResumeError):
    """The file with the name and contact lines is missing or unusable."""


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    contact: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResumeRun:
    """Where a resume run stands, as the API and the CLI show it."""

    resume_id: int
    posting_id: int
    status: str  # awaiting_approval | approved | failed | working
    content: ResumeContent | None
    findings: tuple[dict[str, Any], ...]
    layout: dict[str, Any] | None
    can_approve: bool
    failure: str | None
    notice: str | None
    cost_usd: Decimal
    snapshot: Snapshot | None = None


# ---- inputs -------------------------------------------------------------------------------------


def load_profile(settings: Settings) -> Profile:
    path = settings.profile_file
    if not path.is_file() and settings.demo_mode and DEMO_PROFILE.is_file():
        path = DEMO_PROFILE
    if not path.is_file():
        raise ProfileError(
            f"{settings.profile_file} not found: create it with your name and contact lines, e.g.\n"
            "name: Ada Lovelace\ncontact:\n  - ada@example.com\n  - London"
        )
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        name = str(data["name"]).strip()
        contact = tuple(str(c).strip() for c in data.get("contact") or [])
    except (yaml.YAMLError, KeyError, TypeError, AttributeError, OSError) as exc:
        raise ProfileError(f"{path} must be YAML with a name and a contact list") from exc
    if not name:
        raise ProfileError(f"{path}: name is empty")
    return Profile(name, contact)


def _period(item: ExperienceItem) -> str | None:
    if item.period_start is None:
        return None
    start = f"{item.period_start.year}"
    end = "Present" if item.period_end is None else f"{item.period_end.year}"
    return f"{start} - {end}"


def education_entries(items: Mapping[str, ExperienceItem]) -> list[ResumeEntry]:
    """Education lines come straight from the education items, not from a model."""
    entries = []
    for item in items.values():
        if item.kind != "education":
            continue
        title = " ".join(item.text.split())
        if len(title) > 120:
            title = title[:119].rstrip() + "…"
        entries.append(ResumeEntry(title=title, organisation=item.org, period=_period(item)))
    return entries[:3]


def hard_keywords(requirements: list[Any]) -> list[str]:
    """Known technology names in the posting's hard requirements (for the coverage warning)."""
    keywords: dict[str, None] = {}
    for req in requirements:
        if req.requirement.type == "hard":
            keywords.update(dict.fromkeys(sorted(terms_in(req.requirement.text))))
    return list(keywords)


def _psycopg_url(settings: Settings) -> str:
    return (
        make_url(settings.database_url)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )


def _saver(settings: Settings):
    return postgres_checkpointer(_psycopg_url(settings))


def _spend_guard(engine: Engine, posting_id: int, limit: Decimal | None):
    """True while what this action has spent on the posting is under ``limit`` (None: no limit)."""
    if limit is None:
        return None
    since = datetime.now(UTC)

    def within() -> bool:
        with engine.connect() as conn:
            return llm_call_repo.cost_for_posting_since(conn, posting_id, since) < limit

    return within


def _deps(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    engine: Engine,
    posting_id: int,
    spend_limit: Decimal | None,
) -> ResumeDeps:
    def render(content: ResumeContent):
        return render_pdf(content, font_dir=settings.font_dir, binary=settings.typst_bin).report

    return ResumeDeps(
        provider=provider,
        prompt=library.load(PROMPT_NAME),
        model=llm_settings.main_model,
        validate=build_validator(engine, provider, library, llm_settings),
        render=render,
        within_budget=_spend_guard(engine, posting_id, spend_limit),
    )


# ---- run state ---------------------------------------------------------------------------------


def _run_from_state(
    resume_id: int,
    posting_id: int,
    state: Any,
    cost: Decimal,
    snapshot: Snapshot | None = None,
) -> ResumeRun:
    values = state.values
    paused = state.next == ("approve",)
    payload: dict[str, Any] = {}
    if paused and state.tasks and state.tasks[0].interrupts:
        payload = state.tasks[0].interrupts[0].value
    status = values.get("status", "working")
    if paused:
        status = "awaiting_approval"
    elif state.next == ("freeze",):
        status = "approving"  # approved by the person, the snapshot not made yet (retry approve)
    content = values.get("content")
    return ResumeRun(
        resume_id=resume_id,
        posting_id=posting_id,
        status=status,
        content=ResumeContent.model_validate(content) if content else None,
        findings=tuple(values.get("findings") or ()),
        layout=values.get("layout"),
        can_approve=bool(payload.get("can_approve")),
        failure=values.get("failure"),
        notice=payload.get("notice"),
        cost_usd=cost,
        snapshot=snapshot,
    )


def _persist(engine: Engine, run: ResumeRun) -> None:
    """Keep the draft row in step with the run (it is what the list and the preview read)."""
    if run.content is None or run.status == "approved":
        return
    bullets = [
        {"text": b.text, "source_item_ids": list(b.source_item_ids)} for b in run.content.bullets()
    ]
    validation = {
        "findings": list(run.findings),
        "layout": run.layout,
        "failure": run.failure,
        "can_approve": run.can_approve,
    }
    with engine.begin() as conn:
        repo.update_draft(
            conn,
            run.resume_id,
            content=run.content.model_dump(mode="json"),
            bullets=bullets,
            validation=validation,
            cost_usd=run.cost_usd,
        )


def _cost(engine: Engine, posting_id: int, since: datetime) -> Decimal:
    with engine.connect() as conn:
        return llm_call_repo.cost_for_posting_since(conn, posting_id, since)


# ---- generate -----------------------------------------------------------------------------------


def generate_resume(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    engine: Engine,
    posting_id: int,
    *,
    include_private: bool = False,
    spend_limit: Decimal | None = None,
) -> ResumeRun:
    """Start a run for ``posting_id`` and stop at the human step (or at a failure). Adds a new
    draft every time; earlier drafts and snapshots are left as they are."""
    include_private = include_private and not settings.demo_mode
    profile = load_profile(settings)
    with engine.connect() as conn:
        posting = jd_repo.get_posting(conn, posting_id)
        if posting is None:
            raise PostingNotFoundError(f"no job posting with id {posting_id}")
        found = fit_repo.latest_assessment_window(conn, posting_id)
        if found is None:
            raise NoAssessmentError(
                "the posting has no fit assessment yet; assess it first (jobagent assess)"
            )
        assessment_id, window = found
        matches = fit_repo.list_matches(conn, assessment_id)
        requirements = fit_repo.list_requirements(conn, posting_id)
        items = experience_repo.list_active_items(conn, include_private=include_private)
    if not posting.jd_text:
        raise ResumeError("the posting has no job description text; paste the full job description")

    ranked: dict[str, None] = {}
    for match in matches:
        if match.verdict in ("met", "partial"):
            ranked.update(dict.fromkeys(i for i in match.evidence_item_ids if i in items))

    with engine.begin() as conn:
        resume_id = repo.create_draft(conn, posting_id=posting_id, career_window=window)
        started = conn.execute(
            text("SELECT created_at FROM resume_version WHERE id = :i"), {"i": resume_id}
        ).scalar_one()
        conn.execute(
            text("UPDATE resume_version SET graph_thread_id = :t WHERE id = :i"),
            {"t": f"resume-{resume_id}", "i": resume_id},
        )
    state_in = initial_state(
        job={
            "title": posting.title,
            "company": posting.company,
            "hard_keywords": hard_keywords(requirements),
            "jd_text": posting.jd_text,
        },
        profile={"name": profile.name, "contact": list(profile.contact)},
        items=items,
        ranked_ids=list(ranked),
        education=education_entries(items),
        career_window=window,
    )
    config = {"configurable": {"thread_id": f"resume-{resume_id}"}}
    deps = _deps(settings, llm_settings, provider, library, engine, posting_id, spend_limit)
    try:
        with _saver(settings) as saver, for_posting(posting_id):
            graph = build_resume_graph(deps, saver)
            graph.invoke(state_in, config)
            run = _run_from_state(
                resume_id, posting_id, graph.get_state(config), _cost(engine, posting_id, started)
            )
    except RenderError as exc:
        raise ResumeError(f"the PDF engine is not available: {exc}") from exc
    _persist(engine, run)
    return run


# ---- act ----------------------------------------------------------------------------------------


def act_on_resume(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    engine: Engine,
    resume_id: int,
    *,
    action: str,
    content: Mapping[str, Any] | None = None,
    note: str | None = None,
    now: datetime | None = None,
    spend_limit: Decimal | None = None,
) -> ResumeRun:
    """Carry a person's answer into the paused run: ``approve``, ``edit`` (with ``content``) or
    ``rewrite`` (with an optional ``note``). Approval makes the snapshot."""
    if action not in {"approve", "edit", "rewrite"}:
        raise ResumeError("action must be approve, edit or rewrite")
    with engine.connect() as conn:
        row = repo.get(conn, resume_id)
    if row is None:
        raise ResumeError(f"no resume version with id {resume_id}")
    if row.status != "draft":
        raise ResumeError(f"resume version {resume_id} is already approved and cannot change")
    thread = row.graph_thread_id or f"resume-{resume_id}"
    config = {"configurable": {"thread_id": thread}}
    deps = _deps(settings, llm_settings, provider, library, engine, row.posting_id, spend_limit)
    deps = replace(
        deps,
        finalize=_finalizer(
            settings, llm_settings, engine, row, deps.prompt.trace_label, now,
        ),
    )  # fmt: skip
    answer: dict[str, Any] = {"action": action}
    if content is not None:
        answer["content"] = dict(content)
    if note:
        answer["note"] = note

    try:
        with _saver(settings) as saver, for_posting(row.posting_id):
            graph = build_resume_graph(deps, saver)
            before = graph.get_state(config)
            if before.next == ("freeze",):
                # an earlier approval failed while making the snapshot: try that step again
                if action != "approve":
                    raise ResumeError(
                        "the last approval did not finish; approve again to retry it "
                        "(edit and rewrite are not possible until it is done)"
                    )
                graph.invoke(None, config)
            elif before.next != ("approve",):
                raise ResumeError(
                    "this resume is not waiting for a decision "
                    f"({before.values.get('status', 'unknown')}); generate a new one"
                )
            else:
                graph.invoke(answer_command(answer), config)
            state = graph.get_state(config)
            run = _run_from_state(
                resume_id, row.posting_id, state, _cost(engine, row.posting_id, row.created_at)
            )
    except RenderError as exc:
        raise ResumeError(f"the PDF engine is not available: {exc}") from exc

    if run.status != "approved":
        _persist(engine, run)
        return run
    snap = state.values["snapshot"]
    return replace(run, can_approve=True, snapshot=Snapshot(**snap) if snap else None)


def _finalizer(
    settings: Settings,
    llm_settings: LLMSettings,
    engine: Engine,
    row: repo.ResumeRow,
    prompt_label: str,
    now: datetime | None,
):
    """What the graph calls at the freeze step: render the approved content one last time and make
    the snapshot from exactly that. Anything it cannot do raises, and the step can be retried."""

    def finalize(content: ResumeContent, items_data: dict[str, Any]) -> dict[str, Any]:
        rendered = render_pdf(content, font_dir=settings.font_dir, binary=settings.typst_bin)
        if not rendered.report.ok:
            raise ResumeError(
                "the approved content no longer fits the page: "
                + "; ".join(rendered.report.problems)
            )
        items = {k: ExperienceItem.model_validate(v) for k, v in items_data.items()}
        with engine.connect() as conn:
            posting = jd_repo.get_posting(conn, row.posting_id)
            cost = llm_call_repo.cost_for_posting_since(conn, row.posting_id, row.created_at)
            findings = (repo.get(conn, row.id).validation or {}).get("findings", [])
        snap = approve_snapshot(
            engine, settings.data_dir, resume_id=row.id, content=content,
            pdf=rendered.pdf, docx=render_docx(content), items=items,
            jd_text=posting.jd_text if posting else None, model=llm_settings.main_model,
            prompt_label=prompt_label, findings=findings, cost_usd=cost,
            now=now or datetime.now(UTC),
        )  # fmt: skip
        return {
            "resume_id": snap.resume_id, "pdf_path": snap.pdf_path, "docx_key": snap.docx_key,
            "pdf_sha256": snap.pdf_sha256, "docx_sha256": snap.docx_sha256,
        }  # fmt: skip

    return finalize


def current_run(settings: Settings, engine: Engine, resume_id: int) -> ResumeRun:
    """Where a resume version stands now (read from the saved run; nothing is executed)."""
    with engine.connect() as conn:
        row = repo.get(conn, resume_id)
    if row is None:
        raise ResumeError(f"no resume version with id {resume_id}")
    if row.status == "approved":
        return ResumeRun(
            row.id,
            row.posting_id,
            "approved",
            ResumeContent.model_validate(row.content) if row.content else None,
            tuple((row.validation or {}).get("findings", ())),
            None,
            True,
            None,
            None,
            row.cost_usd,
        )
    with _saver(settings) as saver:
        state = read_state(saver, row.graph_thread_id or f"resume-{resume_id}")
    if not state.values:
        raise ResumeError(f"resume version {resume_id} has no saved run")
    return _run_from_state(resume_id, row.posting_id, state, row.cost_usd)


def preview_pdf(settings: Settings, engine: Engine, resume_id: int) -> bytes:
    """The PDF of a draft's current content, rendered on demand (the screen's preview)."""
    with engine.connect() as conn:
        row = repo.get(conn, resume_id)
    if row is None or row.content is None:
        raise ResumeError(f"resume version {resume_id} has no content yet")
    rendered = render_pdf(
        ResumeContent.model_validate(row.content),
        font_dir=settings.font_dir,
        binary=settings.typst_bin,
    )
    return rendered.pdf


def describe(run: ResumeRun) -> str:
    """A short plain-text summary for the CLI."""
    lines = [f"resume {run.resume_id}: {run.status} (cost ${run.cost_usd:.4f})"]
    if run.failure:
        lines.append(f"failed: {run.failure}")
    if run.notice:
        lines.append(f"note: {run.notice}")
    blocks = [f for f in run.findings if f["level"] == "block"]
    warns = [f for f in run.findings if f["level"] == "warn"]
    lines.append(f"findings: {len(blocks)} blocking, {len(warns)} warnings")
    for f in [*blocks, *warns][:10]:
        where = "" if f["bullet_index"] is None else f" bullet {f['bullet_index'] + 1}"
        lines.append(f"  [{f['level']}] {f['validator']}{where}: {f['message']}")
    if run.layout:
        lines.append(
            f"layout: {run.layout['pages']} page(s), "
            f"{run.layout['foot_whitespace']:.0%} empty at the foot"
        )
    if run.status == "awaiting_approval":
        lines.append(
            "approvable" if run.can_approve else "NOT approvable yet (see findings/layout)"
        )
    if run.snapshot:
        lines.append(f"snapshot: {run.snapshot.pdf_path}")
    return "\n".join(lines)


def dump(run: ResumeRun) -> str:
    """The run as JSON (for scripts)."""
    return json.dumps(
        {
            "resume_id": run.resume_id,
            "status": run.status,
            "can_approve": run.can_approve,
            "failure": run.failure,
            "findings": list(run.findings),
            "layout": run.layout,
            "cost_usd": str(run.cost_usd),
            "content": run.content.model_dump(mode="json") if run.content else None,
        },
        ensure_ascii=False,
        indent=2,
    )


def posting_of(engine: Engine, resume_id: int) -> int | None:
    """The posting a resume version belongs to, or None when there is no such version."""
    with engine.connect() as conn:
        row = repo.get(conn, resume_id)
    return None if row is None else row.posting_id


def assert_draft_of(engine: Engine, resume_id: int, posting_id: int) -> None:
    """Refuse early (before any money is reserved) when the version is not an open draft of the
    posting."""
    with engine.connect() as conn:
        row = repo.get(conn, resume_id)
    if row is None or row.posting_id != posting_id:
        raise ResumeError("no such resume for this posting")
    if row.status != "draft":
        raise ResumeError(f"resume version {resume_id} is already approved and cannot change")
