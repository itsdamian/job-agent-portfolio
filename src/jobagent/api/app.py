"""The REST API for the front end (plan D10): the daily list, triage, pasting a full job
description, the import status and the search preferences.

Handlers are thin: everything is done by ``services``. Failures become one JSON shape,
``{"error": {"code", "message"}}``, with messages that never carry input, tokens, SQL or model
output. Run: ``uvicorn --factory jobagent.api.app:create_app``.
"""

import logging
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Annotated
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from jobagent.api import auth, schemas
from jobagent.core.preference import JobPreference
from jobagent.services import (
    applications,
    budget,
    capabilities,
    daily,
    embeddings,
    jd,
    jobs,
    prepare,
    rules,
    snapshots,
    status,
)
from jobagent.services import preference as preference_service
from jobagent.services import resume as resume_service
from jobagent.services.capabilities import KeyHealth
from jobagent.services.runtime import (
    Embedder,
    EmbedderError,
    EmbeddingMismatchError,
    LLMError,
    LLMProvider,
    PromptError,
    PromptLibrary,
    build_runtime,
)
from jobagent.settings import (
    GmailSettings,
    LLMSettings,
    Settings,
    load_gmail_settings,
    load_llm_settings,
    load_settings,
)

log = logging.getLogger("jobagent.api")


@dataclass(slots=True)
class ApiDeps:
    """Everything the handlers use besides the services; tests pass scripted ones."""

    settings: Settings
    llm_settings: LLMSettings
    provider: LLMProvider
    library: PromptLibrary
    get_embedder: Callable[[], Embedder]
    engine: Engine
    # Starts a manual import in the background; the default runs daily.run_daily in a thread.
    start_ingest: Callable[[], None]
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    today: Callable[[], date] | None = None
    # What the capabilities endpoint knows about the keys, and how it probes the embedder and
    # Gmail; tests replace the probes.
    key_health: KeyHealth = field(default_factory=KeyHealth)
    gmail_settings: GmailSettings | None = None
    probe_embedder: Callable[[], capabilities.Probe] | None = None

    def as_of(self) -> date:
        if self.today is not None:
            return self.today()
        return self.now().astimezone(ZoneInfo(self.settings.timezone)).date()


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code, self.code, self.message = status_code, code, message


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status_code)


def default_deps() -> ApiDeps:
    """Dependencies from the environment (the uvicorn factory path)."""
    settings = load_settings()
    llm_settings = load_llm_settings()
    gmail_settings = load_gmail_settings()
    runtime = build_runtime(settings, llm_settings)
    rules.ensure_rules(runtime.engine)  # a rule without its function stops the start
    embeddings.warn_on_mismatch(settings, runtime.engine)
    daily_deps = daily.build_daily_deps(
        settings, llm_settings, gmail_settings, engine=runtime.engine, key_health=runtime.key_health
    )
    runner = _BackgroundImport(
        lambda: daily.run_daily(settings, llm_settings, daily_deps, trigger="manual")
    )
    return ApiDeps(
        settings=settings,
        llm_settings=llm_settings,
        provider=runtime.provider,
        library=runtime.library,
        get_embedder=runtime.get_embedder,
        engine=runtime.engine,
        start_ingest=runner.start,
        key_health=runtime.key_health,
        gmail_settings=gmail_settings,
    )


class _BackgroundImport:
    """Runs one import at a time in a thread so the request can return at once."""

    def __init__(self, run: Callable[[], object]) -> None:
        self._run = run
        self._lock = threading.Lock()

    def start(self) -> None:
        if not self._lock.acquire(blocking=False):
            raise ApiError(409, "import_running", "an import is already running")
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        try:
            self._run()
        except Exception as exc:  # recorded on the ingest_run row; never crash the thread loudly
            detail = f" ({exc})" if isinstance(exc, daily.SAFE_ERRORS) else ""
            log.error("manual import failed: %s%s", type(exc).__name__, detail)
        finally:
            self._lock.release()


def create_app(deps: ApiDeps | None = None) -> FastAPI:
    """Build the app. Without ``deps`` everything comes from the environment."""
    resolved = deps or default_deps()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if deps is None:  # only an engine we created ourselves
            resolved.engine.dispose()

    app = FastAPI(title="jobagent", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.deps = resolved

    if resolved.settings.auth_mode == "token":
        token = resolved.settings.api_token
        assert token is not None  # Settings refuses auth_mode=token without a token
        secret = token.get_secret_value()

        @app.middleware("http")
        async def _auth(request: Request, call_next):
            return await auth.require_token(request, call_next, token=secret)

    _register_errors(app)

    def get_deps() -> ApiDeps:
        return resolved

    Deps = Annotated[ApiDeps, Depends(get_deps)]

    def private_ok() -> bool:
        return not resolved.settings.demo_mode

    @app.get("/api/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # --- what works right now -------------------------------------------------------------

    @app.get("/api/capabilities", response_model=schemas.CapabilitiesOut)
    def get_capabilities(
        d: Deps,
        online: Annotated[
            bool, Query(description="Also ask the vendors whether the API keys are accepted.")
        ] = False,
    ) -> schemas.CapabilitiesOut:
        if online:
            d.key_health.refresh(d.llm_settings, d.now())
        gmail = d.gmail_settings or GmailSettings(data_dir=d.settings.data_dir)
        embedder = (
            d.probe_embedder() if d.probe_embedder else capabilities.probe_embedder(d.settings)
        )
        caps = capabilities.compute_capabilities(
            d.llm_settings,
            embedder=embedder,
            gmail=capabilities.probe_gmail(gmail),
            rejected_keys=d.key_health.rejected(),
        )
        return schemas.capabilities_out(caps, d.key_health)

    @app.get("/api/llm/usage", response_model=schemas.LLMUsageOut)
    def llm_usage(d: Deps) -> schemas.LLMUsageOut:
        usage, by_purpose = budget.usage_with_breakdown(
            d.engine, d.llm_settings, now=d.now(), timezone=d.settings.timezone
        )
        return schemas.llm_usage_out(usage, by_purpose)

    # --- the daily list -------------------------------------------------------------------

    @app.get("/api/jobs", response_model=schemas.JobListOut)
    def list_jobs(
        d: Deps,
        days: Annotated[int, Query(ge=1, le=jobs.MAX_DAYS)] = 1,
        min_score: Annotated[int | None, Query(ge=0, le=100)] = None,
        include_filtered: bool = False,
        include_dismissed: bool = False,
        triage: Annotated[list[str] | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=jobs.MAX_LIMIT)] = jobs.MAX_LIMIT,
    ) -> schemas.JobListOut:
        result = jobs.list_jobs(
            d.engine,
            now=d.now(),
            days=days,
            min_score=min_score,
            include_filtered=include_filtered,
            include_dismissed=include_dismissed,
            triage=triage,
            limit=limit,
            include_private=private_ok(),
        )
        items = [schemas.job_out(j) for j in result.jobs]
        return schemas.JobListOut(jobs=items, count=len(items), filtered_out=result.filtered_out)

    @app.get("/api/jobs/{posting_id}", response_model=schemas.JobDetailOut)
    def job_detail(posting_id: int, d: Deps) -> schemas.JobDetailOut:
        return schemas.detail_out(
            jobs.get_job_detail(d.engine, posting_id, include_private=private_ok())
        )

    @app.patch("/api/jobs/{posting_id}", response_model=schemas.JobOut)
    def triage(posting_id: int, body: schemas.TriageIn, d: Deps) -> schemas.JobOut:
        try:
            job = jobs.set_triage(
                d.engine, posting_id, body.triage_status, include_private=private_ok()
            )
        except ValueError:
            raise ApiError(
                422, "invalid_triage_status",
                f"triage_status must be one of {', '.join(jobs.TRIAGE_STATUSES)}",
            ) from None  # fmt: skip
        return schemas.job_out(job)

    # --- pasting a full job description -------------------------------------------------------

    @app.put("/api/jobs/{posting_id}/jd", response_model=schemas.PasteJDOut)
    def paste_jd(
        posting_id: int, body: schemas.PasteJDIn, d: Deps, confirm: bool = False
    ) -> schemas.PasteJDOut:
        job = jobs.get_job(d.engine, posting_id)
        if job.triage_status != "shortlisted":
            # spec 4.1: the full flow starts after the posting is added to the candidates
            raise ApiError(409, "not_shortlisted", "add the posting to the candidates first")
        embedder = d.get_embedder()
        embeddings.ensure_ready(d.engine, embedder)  # before the model is paid for
        with prepare.reserved(
            d.settings, d.llm_settings, d.engine, posting_id, prepare.PARSE_AND_ASSESS,
            confirm=confirm, now=d.now(),
        ):  # fmt: skip
            result = jd.submit_jd(
                d.settings, d.llm_settings, d.provider, d.library, embedder, posting_id,
                body.jd_text, as_of=d.as_of(), include_private=private_ok(), engine=d.engine,
            )  # fmt: skip
        detail = jobs.get_job_detail(d.engine, posting_id, include_private=private_ok())
        return schemas.PasteJDOut(reused=result.reused, detail=schemas.detail_out(detail))

    @app.post("/api/jobs/{posting_id}/accept-requirements", response_model=schemas.JobDetailOut)
    def accept_requirements(
        posting_id: int, d: Deps, confirm: bool = False
    ) -> schemas.JobDetailOut:
        jobs.get_job(d.engine, posting_id)  # 404 before anything is reserved
        embedder = d.get_embedder()
        embeddings.ensure_ready(d.engine, embedder)  # before the model is paid for
        with prepare.reserved(
            d.settings, d.llm_settings, d.engine, posting_id, prepare.ASSESS_ONLY,
            confirm=confirm, now=d.now(),
        ):  # fmt: skip
            jd.accept_requirements(
                d.settings, d.llm_settings, d.provider, d.library, embedder, posting_id,
                as_of=d.as_of(), include_private=private_ok(), engine=d.engine,
            )  # fmt: skip
        return schemas.detail_out(
            jobs.get_job_detail(d.engine, posting_id, include_private=private_ok())
        )

    # --- applications -------------------------------------------------------------------------

    @app.put("/api/jobs/{posting_id}/application", response_model=schemas.ApplicationOut)
    def put_application(
        posting_id: int, body: schemas.ApplicationIn, d: Deps
    ) -> schemas.ApplicationOut:
        done = applications.put(
            d.engine,
            posting_id,
            status=body.status,
            applied_on=body.applied_on,
            note=body.note,
            resume_version_id=body.resume_version_id,
            today=d.as_of(),
        )
        return application_out(done, d)

    def application_out(done: applications.Application, d: ApiDeps) -> schemas.ApplicationOut:
        return schemas.ApplicationOut(
            posting_id=done.posting_id,
            status=done.status,
            applied_on=done.applied_on,
            note=done.note,
            resume_version_id=done.resume_version_id,
            score=schemas.score_at_apply_out(done.score_at_apply, demo_mode=d.settings.demo_mode),
        )

    @app.get("/api/jobs/{posting_id}/application", response_model=schemas.ApplicationOut)
    def get_application(posting_id: int, d: Deps) -> schemas.ApplicationOut:
        jobs.get_job(d.engine, posting_id)
        found = applications.get(d.engine, posting_id)
        if found is None:
            return schemas.ApplicationOut(
                posting_id=posting_id, status="none", applied_on=None, note=None,
                resume_version_id=None,
            )  # fmt: skip
        return application_out(found, d)

    @app.get("/api/applications", response_model=list[schemas.AppliedEntryOut])
    def applied_history(d: Deps) -> list[schemas.AppliedEntryOut]:
        return [
            schemas.AppliedEntryOut(
                posting_id=e.posting_id, company=e.company, title=e.title,
                applied_on=e.applied_on, note=e.note, resume_version_id=e.resume_version_id,
                score=schemas.score_at_apply_out(e.score_at_apply, demo_mode=d.settings.demo_mode),
            )
            for e in applications.list_applied(d.engine)
        ]  # fmt: skip

    # --- prepare an application ---------------------------------------------------------------

    def prepare_out(st: prepare.PrepareStatus) -> schemas.PrepareOut:
        return schemas.PrepareOut(
            run_id=st.run_id,
            state=st.state,
            steps=[schemas.StepOut(step=x.step, status=x.status, error=x.error) for x in st.steps],
            estimate_usd=f"{st.estimate_usd:.4f}",
            resume_version_id=st.resume_version_id,
        )

    @app.post("/api/jobs/{posting_id}/prepare", status_code=202, response_model=schemas.PrepareOut)
    def start_prepare(
        posting_id: int,
        d: Deps,
        background: BackgroundTasks,
        body: schemas.PrepareIn | None = None,
        confirm: bool = False,
    ) -> schemas.PrepareOut:
        caps = capabilities.compute_capabilities(
            d.llm_settings,
            embedder=d.probe_embedder()
            if d.probe_embedder
            else capabilities.probe_embedder(d.settings),
            gmail="ok",
            rejected_keys=d.key_health.rejected(),
        )
        gate = next((f for f in caps.features if f.id == "resume_generation"), None)
        if gate is not None and gate.status != "available":
            raise ApiError(409, "feature_unavailable", gate.detail or "resume generation is off")
        embedder = d.get_embedder()  # before anything is reserved: a failure here costs nothing
        embeddings.ensure_ready(d.engine, embedder)
        started = prepare.begin(
            d.settings, d.llm_settings, d.engine, posting_id,
            confirm=confirm, jd_text=body.jd_text if body else None, now=d.now(),
        )  # fmt: skip
        assert started.run_id is not None
        background.add_task(
            prepare.execute, d.settings, d.llm_settings, d.provider, d.library, embedder,
            d.engine, posting_id, started.run_id, started.reservation_id,
            as_of=d.as_of(), include_private=private_ok(), now=d.now(),
        )  # fmt: skip
        return prepare_out(started)

    @app.get("/api/jobs/{posting_id}/prepare/estimate", response_model=schemas.EstimateOut)
    def estimate_prepare(posting_id: int, d: Deps) -> schemas.EstimateOut:
        f = prepare.forecast(d.settings, d.llm_settings, d.engine, posting_id, now=d.now())
        return schemas.EstimateOut(
            steps=list(f.steps),
            estimate_usd=f"{f.estimate_usd:.4f}",
            estimate_tokens=f.estimate_tokens,
            outcome=f.outcome,
            run_number=f.run_number,
            confirm_after=f.usage.confirm_after,
            spent_usd=f"{f.usage.spent_usd:.4f}",
            reserved_usd=f"{f.usage.reserved_usd:.4f}",
            remaining_usd=f"{f.usage.remaining_usd:.4f}",
            budget_usd=f"{f.usage.budget_usd:.4f}",
        )

    @app.get("/api/jobs/{posting_id}/prepare", response_model=schemas.PrepareOut)
    def get_prepare(posting_id: int, d: Deps) -> schemas.PrepareOut:
        jobs.get_job(d.engine, posting_id)  # 404 for a posting that does not exist
        return prepare_out(prepare.status(d.engine, posting_id, now=d.now()))

    # --- review a drafted resume ----------------------------------------------------------------

    def resume_out(run: resume_service.ResumeRun) -> schemas.ResumeRunOut:
        return schemas.ResumeRunOut(
            resume_id=run.resume_id,
            status=run.status,
            can_approve=run.can_approve,
            content=run.content.model_dump(mode="json") if run.content else None,
            findings=[schemas.FindingOut(**f) for f in run.findings],
            layout=run.layout,
            failure=run.failure,
            notice=run.notice,
            cost_usd=f"{run.cost_usd:.4f}",
            snapshot_id=run.snapshot.resume_id if run.snapshot else None,
        )

    def own_resume(d: ApiDeps, posting_id: int, resume_id: int) -> None:
        if resume_service.posting_of(d.engine, resume_id) != posting_id:
            raise ApiError(404, "not_found", "no such resume for this posting")

    @app.get("/api/jobs/{posting_id}/resume/{resume_id}", response_model=schemas.ResumeRunOut)
    def get_resume(posting_id: int, resume_id: int, d: Deps) -> schemas.ResumeRunOut:
        own_resume(d, posting_id, resume_id)
        return resume_out(resume_service.current_run(d.settings, d.engine, resume_id))

    @app.get("/api/jobs/{posting_id}/resume/{resume_id}/preview.pdf")
    def preview_resume(posting_id: int, resume_id: int, d: Deps) -> Response:
        own_resume(d, posting_id, resume_id)
        pdf = resume_service.preview_pdf(d.settings, d.engine, resume_id)
        return Response(pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})

    @app.post(
        "/api/jobs/{posting_id}/resume/{resume_id}/approve", response_model=schemas.ResumeRunOut
    )
    def approve_resume(posting_id: int, resume_id: int, d: Deps) -> schemas.ResumeRunOut:
        own_resume(d, posting_id, resume_id)
        run = resume_service.act_on_resume(
            d.settings, d.llm_settings, d.provider, d.library, d.engine, resume_id,
            action="approve", now=d.now(),
        )  # fmt: skip
        return resume_out(run)

    @app.post("/api/jobs/{posting_id}/resume/{resume_id}/edit", response_model=schemas.ResumeRunOut)
    def edit_resume(
        posting_id: int,
        resume_id: int,
        body: schemas.ResumeEditIn,
        d: Deps,
        confirm: bool = False,
    ) -> schemas.ResumeRunOut:
        own_resume(d, posting_id, resume_id)
        run = prepare.edit(
            d.settings, d.llm_settings, d.provider, d.library, d.engine, resume_id, posting_id,
            body.content, confirm=confirm, now=d.now(),
        )  # fmt: skip
        return resume_out(run)

    @app.post(
        "/api/jobs/{posting_id}/resume/{resume_id}/rewrite", response_model=schemas.ResumeRunOut
    )
    def rewrite_resume(
        posting_id: int,
        resume_id: int,
        d: Deps,
        body: schemas.ResumeRewriteIn | None = None,
        confirm: bool = False,
    ) -> schemas.ResumeRunOut:
        own_resume(d, posting_id, resume_id)
        run = prepare.rewrite(
            d.settings, d.llm_settings, d.provider, d.library, d.engine, resume_id, posting_id,
            note=body.note if body else None, confirm=confirm, now=d.now(),
        )  # fmt: skip
        return resume_out(run)

    # --- snapshots ------------------------------------------------------------------------------

    @app.get("/api/jobs/{posting_id}/snapshots", response_model=list[schemas.SnapshotOut])
    def list_snapshots(posting_id: int, d: Deps) -> list[schemas.SnapshotOut]:
        jobs.get_job(d.engine, posting_id)
        rows = snapshots.list_snapshots(d.engine, posting_id)
        return [
            schemas.SnapshotOut(
                id=r.id, posting_id=r.posting_id, approved_at=r.approved_at,
                cost_usd=f"{r.cost_usd:.4f}", model=(r.source_record or {}).get("model"),
                pdf_sha256=r.pdf_sha256, docx_sha256=r.docx_sha256,
            )
            for r in rows
            if r.approved_at is not None
        ]  # fmt: skip

    _KINDS = {
        "pdf": ("application/pdf", ".pdf"),
        "docx": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".docx",
        ),
        "source": ("application/json", ".source.json"),
    }

    @app.get("/api/snapshots/{snapshot_id}/{kind}")
    def download_snapshot(snapshot_id: int, kind: str, d: Deps) -> Response:
        if kind not in _KINDS:
            raise ApiError(404, "not_found", "no such snapshot file")
        row = snapshots.get_snapshot(d.engine, snapshot_id)
        if row is None:
            raise ApiError(404, "not_found", "no such snapshot")
        data = snapshots.read_verified(d.settings.data_dir, row, kind)
        name = snapshots.labels(d.engine)[snapshot_id] + _KINDS[kind][1]
        return Response(
            data,
            media_type=_KINDS[kind][0],
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/snapshots.zip")
    def download_all_snapshots(d: Deps) -> Response:
        chunks = snapshots.export_zip(
            d.engine, d.settings.data_dir, label=snapshots.labels(d.engine)
        )
        if chunks is None:
            raise ApiError(404, "no_snapshots", "there are no approved resumes to export yet")
        return StreamingResponse(
            chunks,
            media_type="application/zip",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''resumes.zip",
                "Cache-Control": "no-store",
            },
        )

    # --- the import ---------------------------------------------------------------------------

    @app.post("/api/ingest/run", status_code=202, response_model=schemas.IngestStartedOut)
    def run_ingest(d: Deps) -> schemas.IngestStartedOut:
        if status.import_is_running(d.engine):
            raise ApiError(409, "import_running", "an import is already running")
        d.start_ingest()
        return schemas.IngestStartedOut(started=True)

    @app.get("/api/ingest/status", response_model=schemas.IngestStatusOut)
    def ingest_status(d: Deps) -> schemas.IngestStatusOut:
        return schemas.status_out(status.ingest_status(d.engine))

    # --- search preferences -------------------------------------------------------------------

    @app.get("/api/preference", response_model=schemas.PreferenceOut)
    def get_preference(d: Deps) -> schemas.PreferenceOut:
        stored = preference_service.get_preference(d.settings, engine=d.engine)
        return schemas.PreferenceOut(
            exists=stored is not None, preference=stored or JobPreference()
        )

    @app.put("/api/preference", response_model=schemas.PreferenceOut)
    def put_preference(body: JobPreference, d: Deps) -> schemas.PreferenceOut:
        preference_service.save_preference(d.settings, body, engine=d.engine)
        return schemas.PreferenceOut(exists=True, preference=body)

    return app


def _register_errors(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(jobs.JobNotFoundError)
    async def _not_found(_: Request, exc: jobs.JobNotFoundError):
        return _error(404, "not_found", "no such job posting")

    @app.exception_handler(jd.PostingNotFoundError)
    async def _posting_not_found(_: Request, exc: jd.PostingNotFoundError):
        return _error(404, "not_found", "no such job posting")

    @app.exception_handler(jd.JDTooLongError)
    async def _too_long(_: Request, exc: jd.JDTooLongError):
        return _error(413, "jd_too_long", str(exc))

    @app.exception_handler(jd.JDChangedError)
    async def _changed(_: Request, exc: jd.JDChangedError):
        return _error(409, "jd_changed", "the job description was replaced while it was parsed")

    @app.exception_handler(jd.NotInReviewError)
    async def _not_in_review(_: Request, exc: jd.NotInReviewError):
        return _error(409, "not_in_review", str(exc))

    @app.exception_handler(jd.NothingToAcceptError)
    async def _nothing(_: Request, exc: jd.NothingToAcceptError):
        return _error(409, "nothing_to_accept", str(exc))

    @app.exception_handler(prepare.PrepareError)
    async def _prepare(_: Request, exc: prepare.PrepareError):
        body = {"code": exc.code, "message": str(exc)}
        if exc.estimate_usd is not None:
            body["estimate_usd"] = f"{exc.estimate_usd:.4f}"
        return JSONResponse({"error": body}, status_code=exc.status)

    @app.exception_handler(resume_service.ResumeError)
    async def _resume(_: Request, exc: resume_service.ResumeError):
        return _error(409, "resume_error", str(exc))

    @app.exception_handler(snapshots.SnapshotError)
    async def _snapshot(_: Request, exc: snapshots.SnapshotError):
        return _error(409, "snapshot_error", str(exc))

    @app.exception_handler(applications.PostingMissingError)
    async def _posting_missing(_: Request, exc: applications.PostingMissingError):
        return _error(404, "not_found", str(exc))

    @app.exception_handler(ValueError)
    async def _value(_: Request, exc: ValueError):
        # services raise ValueError for input they refuse, with messages free of the input
        return _error(422, "invalid_input", str(exc))

    @app.exception_handler(LLMError)
    async def _llm(_: Request, exc: LLMError):
        return _error(502, "llm_failed", f"the language model call failed ({type(exc).__name__})")

    @app.exception_handler(PromptError)
    async def _prompt(_: Request, exc: PromptError):
        return _error(500, "prompt_unavailable", "a required prompt file is missing or unusable")

    @app.exception_handler(EmbedderError)
    async def _embedder(_: Request, exc: EmbedderError):
        if isinstance(exc, EmbeddingMismatchError):
            # model names and the fix only, nothing private
            return _error(503, "embedding_mismatch", str(exc))
        return _error(503, "embedder_unavailable", "the embedding service is not available")

    @app.exception_handler(SQLAlchemyError)
    async def _database(_: Request, exc: SQLAlchemyError):
        log.error("database error: %s", type(exc).__name__)
        return _error(503, "database_unavailable", "the database is not available")

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        # Only where and what, never the submitted value.
        details = [
            {"loc": [str(p) for p in e.get("loc", ())], "msg": str(e.get("msg", ""))}
            for e in exc.errors()
        ]
        return JSONResponse(
            {
                "error": {
                    "code": "validation_error",
                    "message": "invalid request",
                    "details": details,
                }
            },
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        return _error(exc.status_code, "http_error", "request not accepted")

    @app.exception_handler(ValidationError)
    async def _pydantic(_: Request, exc: ValidationError):
        return _error(422, "validation_error", "invalid data")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        log.error("unexpected error: %s", type(exc).__name__)
        return _error(500, "internal_error", "something went wrong")
