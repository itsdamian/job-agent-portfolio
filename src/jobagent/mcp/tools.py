"""The nine MCP tools (R6, spec 4.6). Each is a thin step over ``services``: the rules, the budget
and the privacy settings are the same as the web api's, because the same functions run.

What a tool writes, and whether it spends money, is said in its description (``server.py``) so a
client can ask the person first. A tool that calls the model goes through the daily budget like
the api does: it returns the estimate and asks for ``confirm=true`` when the limits say so.

Errors are turned into short messages by ``safe``: never a key, a path or a host name.
"""

import functools
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from jobagent.core.fit import AssessmentError
from jobagent.services import applications, assess, gaps, jd, jobs, prepare
from jobagent.services import experience as experience_service
from jobagent.services import resume as resume_service
from jobagent.services.runtime import (
    Embedder,
    EmbedderError,
    LLMError,
    LLMProvider,
    PromptError,
    PromptLibrary,
)
from jobagent.settings import LLMSettings, Settings

log = logging.getLogger("jobagent.mcp")


@dataclass(slots=True)
class McpDeps:
    """Everything the tools use; tests pass scripted ones."""

    settings: Settings
    llm_settings: LLMSettings
    provider: LLMProvider
    library: PromptLibrary
    get_embedder: Callable[[], Embedder]
    engine: Engine
    # Runs the import and screening once (the real one needs the Gmail token).
    run_ingest: Callable[[], Any]
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    def as_of(self) -> date:
        from zoneinfo import ZoneInfo

        return self.now().astimezone(ZoneInfo(self.settings.timezone)).date()

    @property
    def private_ok(self) -> bool:
        """Private experience items are shown unless demo mode is on (the same rule as the api)."""
        return not self.settings.demo_mode


def safe[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Run a tool; turn any failure into a short message that leaks nothing."""

    @functools.wraps(fn)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except prepare.NeedsConfirmationError as exc:
            raise ToolError(
                f"{exc} Ask the person, then call again with confirm=true."
                + _estimate(exc.estimate_usd)
            ) from None
        except prepare.PrepareError as exc:
            raise ToolError(f"{exc}{_estimate(exc.estimate_usd)}") from None
        except LLMError as exc:
            raise ToolError(f"the language model call failed ({type(exc).__name__})") from None
        except EmbedderError:
            raise ToolError("the embedding service is not available") from None
        except PromptError:
            raise ToolError("a required prompt file is missing or unusable") from None
        except SQLAlchemyError:
            raise ToolError("the database is not available") from None
        except (
            ValueError,
            LookupError,
            resume_service.ResumeError,
            AssessmentError,
            jd.NotInReviewError,
            jd.NothingToAcceptError,
        ) as exc:
            raise ToolError(str(exc)[:500]) from None
        except Exception as exc:  # anything else: the type only, the detail goes to the log
            log.error("tool failed: %s", type(exc).__name__)
            raise ToolError(f"unexpected error ({type(exc).__name__})") from None

    return run


def _estimate(usd: Decimal | None) -> str:
    return "" if usd is None else f" Estimated cost up to ${usd:.2f}."


# ---- shapes ---------------------------------------------------------------------------------


class ItemHit(BaseModel):
    id: str
    kind: str
    org: str | None
    text: str
    tags: list[str]
    status: str
    score: float
    similarity: float | None


class SearchOut(BaseModel):
    hits: list[ItemHit]


class RequirementOut(BaseModel):
    text: str
    type: str
    category: str


class ParsedJob(BaseModel):
    posting_id: int
    created: bool
    parse_status: str  # parsed | needs_review
    requirements: list[RequirementOut]
    review_reasons: list[str]


class MatchRow(BaseModel):
    requirement: str
    type: str
    verdict: str  # met | partial | gap
    evidence_item_ids: list[str]
    reason: str


class FitOut(BaseModel):
    posting_id: int
    overall_score: int | None
    recommendation: str | None
    summary: str | None
    career_window: str | None
    matches: list[MatchRow]
    withheld: bool = False  # demo mode: the assessment used private items and is not shown


class FindingOut(BaseModel):
    validator: str
    bullet_index: int | None
    level: str
    message: str


class BulletOut(BaseModel):
    text: str
    source_item_ids: list[str]


class ResumeOut(BaseModel):
    resume_id: int
    status: str
    can_approve: bool
    failure: str | None
    findings: list[FindingOut]
    pages: int | None
    bullets: list[BulletOut]
    cost_usd: str


class ApprovedOut(BaseModel):
    resume_id: int
    status: str
    snapshot_id: int | None
    pdf_sha256: str | None
    docx_sha256: str | None
    note: str = "The files are in the app's snapshots folder; download them in the web app."


class ApplicationOut(BaseModel):
    posting_id: int
    status: str
    applied_on: str | None
    note: str | None
    resume_version_id: int | None


class GapOut(BaseModel):
    assessed_postings: int
    verdicts: dict[str, int]
    by_category: dict[str, dict[str, int]]
    top_gaps: list[dict[str, Any]]


class IngestOut(BaseModel):
    status: str
    emails_processed: int
    new_jobs: int
    duplicate_jobs: int
    screened: int | None
    screening_note: str | None


class JobRow(BaseModel):
    id: int
    company: str
    title: str
    location: str | None
    salary: str | None
    score: int | None
    reason: str | None
    hard_filter_passed: bool | None
    triage_status: str


class DailyOut(BaseModel):
    jobs: list[JobRow]
    hidden_by_filters: int


Confirm = Annotated[
    bool,
    Field(description="Set true only after the person agreed to the estimated cost."),
]


class Tools:
    """The nine tools as methods; ``server.py`` registers them with their descriptions."""

    def __init__(self, deps: McpDeps) -> None:
        self.d = deps

    # -- reads -------------------------------------------------------------------------------

    @safe
    def search_experience(
        self,
        query: Annotated[str, Field(min_length=1, max_length=500)],
        k: Annotated[int, Field(ge=1, le=20)] = 8,
        tags: list[str] | None = None,
    ) -> SearchOut:
        hits = experience_service.search(
            self.d.settings,
            query,
            tags=tags,
            k=k,
            include_private=self.d.private_ok,
            embedder=self.d.get_embedder(),
            engine=self.d.engine,
        )
        return SearchOut(
            hits=[
                ItemHit(
                    id=h.id, kind=h.kind, org=h.org, text=h.text, tags=list(h.tags),
                    status=h.status, score=h.score, similarity=h.similarity,
                )
                for h in hits
            ]
        )  # fmt: skip

    @safe
    def gap_report(self, limit: Annotated[int, Field(ge=1, le=50)] = 10) -> GapOut:
        report = gaps.gap_report(self.d.engine, include_private=self.d.private_ok, limit=limit)
        return GapOut(
            assessed_postings=report.assessed_postings,
            verdicts=report.verdicts,
            by_category=report.by_category,
            top_gaps=[
                {"requirement": g.requirement, "postings": g.postings, "hard": g.hard,
                 "category": g.category}
                for g in report.top_gaps
            ],
        )  # fmt: skip

    @safe
    def list_daily_jobs(
        self,
        days: Annotated[int, Field(ge=1, le=jobs.MAX_DAYS)] = 1,
        min_score: Annotated[int | None, Field(ge=0, le=100)] = None,
        include_filtered: bool = False,
        limit: Annotated[int, Field(ge=1, le=100)] = 30,
    ) -> DailyOut:
        result = jobs.list_jobs(
            self.d.engine, now=self.d.now(), days=days, min_score=min_score,
            include_filtered=include_filtered, limit=limit, include_private=self.d.private_ok,
        )  # fmt: skip
        return DailyOut(
            jobs=[
                JobRow(
                    id=j.id, company=j.company, title=j.title, location=j.location,
                    salary=j.salary_text,
                    score=j.screening.score if j.screening else None,
                    reason=j.screening.reason if j.screening else None,
                    hard_filter_passed=j.screening.hard_filter_passed if j.screening else None,
                    triage_status=j.triage_status,
                )
                for j in result.jobs
            ],
            hidden_by_filters=result.filtered_out,
        )  # fmt: skip

    # -- writes ------------------------------------------------------------------------------

    @safe
    def parse_job(
        self,
        jd_text: Annotated[str, Field(min_length=1, max_length=200_000)],
        posting_id: int | None = None,
        company: Annotated[str | None, Field(max_length=200)] = None,
        title: Annotated[str | None, Field(max_length=200)] = None,
        confirm: Confirm = False,
    ) -> ParsedJob:
        created = False
        if posting_id is None:
            if not company or not title:
                raise ToolError("give posting_id, or company and title to create the posting")
            posting_id, created = jobs.create_manual_posting(
                self.d.engine, company=company, title=title
            )
        else:
            jobs.get_job(self.d.engine, posting_id)  # not found: a clear message
        with prepare.reserved(
            self.d.settings, self.d.llm_settings, self.d.engine, posting_id,
            {"parse_jd"}, confirm=confirm, now=self.d.now(),
        ):  # fmt: skip
            result = jd.submit_jd(
                self.d.settings, self.d.llm_settings, self.d.provider, self.d.library,
                self.d.get_embedder(), posting_id, jd_text, as_of=self.d.as_of(),
                assess=False, include_private=self.d.private_ok, engine=self.d.engine,
            )  # fmt: skip
        return ParsedJob(
            posting_id=posting_id,
            created=created,
            parse_status=result.parse_status,
            requirements=[
                RequirementOut(
                    text=r.requirement.text,
                    type=r.requirement.type,
                    category=r.requirement.category,
                )
                for r in result.requirements
            ],
            review_reasons=[
                str(i.get("message", ""))[:200] for i in result.issues if i.get("type") == "reason"
            ],
        )

    @safe
    def evaluate_fit(self, posting_id: int, confirm: Confirm = False) -> FitOut:
        jobs.get_job(self.d.engine, posting_id)
        with prepare.reserved(
            self.d.settings, self.d.llm_settings, self.d.engine, posting_id,
            prepare.ASSESS_ONLY, confirm=confirm, now=self.d.now(),
        ):  # fmt: skip
            assess.assess_posting(
                self.d.settings, self.d.llm_settings, self.d.provider, self.d.library,
                self.d.get_embedder(), posting_id, as_of=self.d.as_of(),
                include_private=self.d.private_ok, engine=self.d.engine,
            )  # fmt: skip
        detail = jobs.get_job_detail(self.d.engine, posting_id, include_private=self.d.private_ok)
        by_id = {r.id: r for r in detail.requirements}
        a = detail.assessment
        if a is None:
            return FitOut(
                posting_id=posting_id, overall_score=None, recommendation=None, summary=None,
                career_window=None, matches=[], withheld=detail.assessment_withheld,
            )  # fmt: skip
        return FitOut(
            posting_id=posting_id,
            overall_score=a.overall_score,
            recommendation=a.recommendation,
            summary=a.recruiter_summary,
            career_window=a.career_window,
            matches=[
                MatchRow(
                    requirement=by_id[m.requirement_id].text if m.requirement_id in by_id else "",
                    type=by_id[m.requirement_id].type if m.requirement_id in by_id else "",
                    verdict=m.verdict, evidence_item_ids=list(m.evidence_item_ids), reason=m.reason,
                )
                for m in a.matches
            ],
        )  # fmt: skip

    @safe
    def generate_resume(self, posting_id: int, confirm: Confirm = False) -> ResumeOut:
        jobs.get_job(self.d.engine, posting_id)
        with prepare.reserved(
            self.d.settings, self.d.llm_settings, self.d.engine, posting_id,
            prepare.RESUME_ONLY, confirm=confirm, now=self.d.now(),
        ) as limit:  # fmt: skip
            run = resume_service.generate_resume(
                self.d.settings, self.d.llm_settings, self.d.provider, self.d.library,
                self.d.engine, posting_id, include_private=self.d.private_ok, spend_limit=limit,
            )  # fmt: skip
        return _resume_out(run)

    @safe
    def approve_resume(self, resume_id: int) -> ApprovedOut:
        run = resume_service.act_on_resume(
            self.d.settings, self.d.llm_settings, self.d.provider, self.d.library, self.d.engine,
            resume_id, action="approve", now=self.d.now(),
        )  # fmt: skip
        snap = run.snapshot
        return ApprovedOut(
            resume_id=resume_id,
            status=run.status,
            snapshot_id=snap.resume_id if snap else None,
            pdf_sha256=snap.pdf_sha256 if snap else None,
            docx_sha256=snap.docx_sha256 if snap else None,
        )

    @safe
    def log_application(
        self,
        posting_id: int,
        status: Literal["applied", "preparing"],
        applied_on: date | None = None,
        note: Annotated[str | None, Field(max_length=2000)] = None,
        resume_version_id: int | None = None,
    ) -> ApplicationOut:
        done = applications.put(
            self.d.engine, posting_id, status=status, applied_on=applied_on, note=note,
            resume_version_id=resume_version_id, today=self.d.as_of(),
        )  # fmt: skip
        return ApplicationOut(
            posting_id=done.posting_id, status=done.status,
            applied_on=done.applied_on.isoformat() if done.applied_on else None,
            note=done.note, resume_version_id=done.resume_version_id,
        )  # fmt: skip

    @safe
    def ingest_job_alerts(self) -> IngestOut:
        result = self.d.run_ingest()
        ingest, screening = result.ingest, result.screening
        return IngestOut(
            status=ingest.status,
            emails_processed=ingest.emails_processed,
            new_jobs=ingest.new_jobs,
            duplicate_jobs=ingest.duplicate_jobs,
            screened=screening.screened if screening else None,
            screening_note=result.screening_error,
        )


def _resume_out(run: resume_service.ResumeRun) -> ResumeOut:
    bullets = (
        [
            BulletOut(text=b.text, source_item_ids=list(b.source_item_ids))
            for b in run.content.bullets()
        ]
        if run.content
        else []
    )
    return ResumeOut(
        resume_id=run.resume_id,
        status=run.status,
        can_approve=run.can_approve,
        failure=run.failure,
        findings=[FindingOut(**f) for f in run.findings],
        pages=(run.layout or {}).get("pages"),
        bullets=bullets,
        cost_usd=f"{run.cost_usd:.4f}",
    )
