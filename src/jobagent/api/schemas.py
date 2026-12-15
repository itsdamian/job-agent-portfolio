"""Response and request bodies of the API (plan D10).

The daily list (``JobOut``) deliberately has no apply / skip recommendation: the first-pass
screening only ranks (spec 4.1). The recommendation exists only in the fit assessment of a
posting that has a full job description (``AssessmentOut``).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from jobagent.core.preference import JobPreference
from jobagent.services import jobs as jobs_service
from jobagent.services.budget import PurposeTotal, Usage
from jobagent.services.capabilities import Capabilities, KeyHealth
from jobagent.services.status import IngestStatus


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MatchedItemOut(Model):
    id: str
    kind: str
    org: str | None
    tags: list[str]


class ScreeningOut(Model):
    score: int
    reason: str | None
    hard_filter_passed: bool
    hard_filter_reasons: list[str]
    matched_items: list[MatchedItemOut]


class JobOut(Model):
    id: int
    source: str
    url: str | None
    company: str
    title: str
    location: str | None
    salary_text: str | None
    first_seen_at: datetime
    seen_count: int
    triage_status: str
    jd_status: str
    jd_parse_status: str
    screening: ScreeningOut | None


class JobListOut(Model):
    jobs: list[JobOut]
    count: int
    filtered_out: int


class TriageIn(Model):
    triage_status: str


class RequirementOut(Model):
    id: int
    text: str
    source_span: str
    type: str
    category: str
    years_min: float | None


class MatchOut(Model):
    requirement_id: int
    verdict: str
    evidence_item_ids: list[str]
    reason: str


class AssessmentOut(Model):
    id: int
    overall_score: int
    recommendation: str
    recruiter_summary: str
    career_window: str
    recent_years: float
    total_years: float
    created_at: datetime
    matches: list[MatchOut]
    manual_checks: list[int]


class JobDetailOut(Model):
    job: JobOut
    has_jd: bool
    requirements: list[RequirementOut]
    parse_issues: list[dict[str, Any]]
    assessment: AssessmentOut | None
    # True when demo mode left out an assessment that was made with private items in view.
    assessment_withheld: bool = False


class PasteJDIn(Model):
    jd_text: str = Field(min_length=1, max_length=200_000)


class PasteJDOut(Model):
    reused: bool
    detail: JobDetailOut


class IngestRunOut(Model):
    id: int
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    emails_processed: int
    new_jobs: int
    duplicate_jobs: int
    error: str | None


class IngestStatusOut(Model):
    running: bool
    last_run: IngestRunOut | None
    last_success_at: datetime | None
    parser_alert: dict[str, Any] | None
    needs_reauth: bool


class IngestStartedOut(Model):
    started: bool


class PreferenceOut(Model):
    exists: bool
    preference: JobPreference


class ErrorBody(Model):
    code: str
    message: str


class ErrorOut(Model):
    error: ErrorBody


def job_out(job: jobs_service.Job) -> JobOut:
    screening = None
    if job.screening is not None:
        s = job.screening
        screening = ScreeningOut(
            score=s.score,
            reason=s.reason,
            hard_filter_passed=s.hard_filter_passed,
            hard_filter_reasons=list(s.hard_filter_reasons),
            matched_items=[
                MatchedItemOut(id=i.id, kind=i.kind, org=i.org, tags=list(i.tags))
                for i in s.matched_items
            ],
        )
    return JobOut(
        id=job.id,
        source=job.source,
        url=job.url,
        company=job.company,
        title=job.title,
        location=job.location,
        salary_text=job.salary_text,
        first_seen_at=job.first_seen_at,
        seen_count=job.seen_count,
        triage_status=job.triage_status,
        jd_status=job.jd_status,
        jd_parse_status=job.jd_parse_status,
        screening=screening,
    )


def detail_out(detail: jobs_service.JobDetail) -> JobDetailOut:
    assessment = None
    if detail.assessment is not None:
        a = detail.assessment
        assessment = AssessmentOut(
            id=a.id,
            overall_score=a.overall_score,
            recommendation=a.recommendation,
            recruiter_summary=a.recruiter_summary,
            career_window=a.career_window,
            recent_years=a.recent_years,
            total_years=a.total_years,
            created_at=a.created_at,
            matches=[
                MatchOut(
                    requirement_id=m.requirement_id,
                    verdict=m.verdict,
                    evidence_item_ids=list(m.evidence_item_ids),
                    reason=m.reason,
                )
                for m in a.matches
            ],
            manual_checks=list(a.manual_checks),
        )
    return JobDetailOut(
        job=job_out(detail.job),
        has_jd=detail.has_jd,
        requirements=[
            RequirementOut(
                id=r.id,
                text=r.text,
                source_span=r.source_span,
                type=r.type,
                category=r.category,
                years_min=r.years_min,
            )
            for r in detail.requirements
        ],
        parse_issues=list(detail.parse_issues),
        assessment=assessment,
        assessment_withheld=detail.assessment_withheld,
    )


def status_out(status: IngestStatus) -> IngestStatusOut:
    run = None
    if status.last_run is not None:
        r = status.last_run
        run = IngestRunOut(
            id=r.id,
            trigger=r.trigger,
            status=r.status,
            started_at=r.started_at,
            finished_at=r.finished_at,
            emails_processed=r.emails_processed,
            new_jobs=r.new_jobs,
            duplicate_jobs=r.duplicate_jobs,
            error=r.error,
        )
    return IngestStatusOut(
        running=status.running,
        last_run=run,
        last_success_at=status.last_success_at,
        parser_alert=status.parser_alert,
        needs_reauth=status.needs_reauth,
    )


class FeatureOut(Model):
    id: str
    status: str  # available | degraded | unavailable
    missing: list[str]
    detail: str


class CapabilitiesOut(Model):
    features: list[FeatureOut]
    # False while the main model cannot be called: the home page says "LLM features are off".
    llm_enabled: bool
    # Last known state of each API key variable that is set: ok | rejected | unreachable |
    # unknown_model. Empty until an online check ran or a real call tested the key.
    keys: dict[str, str]
    keys_checked_at: datetime | None


def capabilities_out(caps: Capabilities, health: KeyHealth) -> CapabilitiesOut:
    return CapabilitiesOut(
        features=[
            FeatureOut(id=f.id, status=f.status, missing=list(f.missing), detail=f.detail)
            for f in caps.features
        ],
        llm_enabled=caps.llm_enabled,
        keys=dict(health.status),
        keys_checked_at=health.checked_at,
    )


class PurposeUsageOut(Model):
    purpose: str  # the call site, named after its answer schema
    calls: int
    failed: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


class LLMUsageOut(Model):
    """Today's model spend against the limits. Money is a decimal string ("0.123456" USD)."""

    day_start: datetime
    day_end: datetime
    spent_usd: Decimal
    reserved_usd: Decimal  # set aside by "prepare application" runs still in progress
    remaining_usd: Decimal
    budget_usd: Decimal
    runs_started: int
    confirm_after: int  # from the run after this many, the caller must confirm
    by_purpose: list[PurposeUsageOut]


def llm_usage_out(usage: Usage, by_purpose: list[PurposeTotal]) -> LLMUsageOut:
    return LLMUsageOut(
        day_start=usage.day_start,
        day_end=usage.day_end,
        spent_usd=usage.spent_usd,
        reserved_usd=usage.reserved_usd,
        remaining_usd=usage.remaining_usd,
        budget_usd=usage.budget_usd,
        runs_started=usage.runs_started,
        confirm_after=usage.confirm_after,
        by_purpose=[
            PurposeUsageOut(
                purpose=t.purpose,
                calls=t.calls,
                failed=t.failed,
                input_tokens=t.input_tokens,
                output_tokens=t.output_tokens,
                cost_usd=t.cost_usd,
            )
            for t in by_purpose
        ],
    )


class ApplicationIn(Model):
    status: Literal["applied", "preparing"]
    applied_on: date | None = None
    note: str | None = Field(default=None, max_length=2000)
    resume_version_id: int | None = None


class AssessmentAtApplyOut(Model):
    overall_score: int
    recommendation: str
    model: str
    assessed_at: str


class ScoreAtApplyOut(Model):
    """What the AI scored the posting when it was marked applied (a frozen copy)."""

    screening_score: int | None
    hard_filter_passed: bool | None
    assessment: AssessmentAtApplyOut | None
    # True when demo mode left out an assessment that was made with private items in view.
    assessment_withheld: bool = False


class ApplicationOut(Model):
    posting_id: int
    status: str
    applied_on: date | None
    note: str | None
    resume_version_id: int | None
    score: ScoreAtApplyOut | None = None


class AppliedEntryOut(Model):
    posting_id: int
    company: str
    title: str
    applied_on: date | None
    note: str | None
    resume_version_id: int | None
    score: ScoreAtApplyOut | None


class PrepareIn(Model):
    jd_text: str | None = Field(default=None, min_length=1, max_length=200_000)


class StepOut(Model):
    step: str
    status: str
    error: str | None


class PrepareOut(Model):
    run_id: int | None
    state: str  # none | running | needs_input | failed | done
    steps: list[StepOut]
    estimate_usd: str
    resume_version_id: int | None


class FindingOut(Model):
    validator: str
    bullet_index: int | None
    level: str
    message: str


class ResumeRunOut(Model):
    resume_id: int
    status: str  # awaiting_approval | approving | approved | failed | working
    can_approve: bool
    content: dict[str, Any] | None
    findings: list[FindingOut]
    layout: dict[str, Any] | None
    failure: str | None
    notice: str | None
    cost_usd: str
    snapshot_id: int | None


class ResumeEditIn(Model):
    content: dict[str, Any]


class ResumeRewriteIn(Model):
    note: str | None = Field(default=None, max_length=500)


class SnapshotOut(Model):
    id: int
    posting_id: int
    approved_at: datetime
    cost_usd: str
    model: str | None
    pdf_sha256: str | None
    docx_sha256: str | None


def score_at_apply_out(raw: dict | None, *, demo_mode: bool) -> ScoreAtApplyOut | None:
    if not raw:
        return None
    found = raw.get("assessment")
    withheld = bool(found and demo_mode and found.get("used_private", True))
    return ScoreAtApplyOut(
        screening_score=raw.get("screening_score"),
        hard_filter_passed=raw.get("hard_filter_passed"),
        assessment=None
        if not found or withheld
        else AssessmentAtApplyOut(
            overall_score=found["overall_score"],
            recommendation=found["recommendation"],
            model=found["model"],
            assessed_at=found["assessed_at"],
        ),
        assessment_withheld=withheld,
    )


class EstimateOut(Model):
    """What "prepare application" would cost now and what the daily limits would say."""

    steps: list[str]  # the steps that would run
    estimate_usd: str
    estimate_tokens: int
    outcome: str  # ok | needs_confirmation | over_budget
    run_number: int  # today's run this would be
    confirm_after: int
    spent_usd: str
    reserved_usd: str
    remaining_usd: str
    budget_usd: str
