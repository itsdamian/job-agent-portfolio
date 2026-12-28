"""Prepare an application: parse the job description, assess the fit, draft the resume (P5-4).

``begin`` saves a pasted job description first (it is never lost to a refusal), checks the budget
and sets up the run; ``execute`` does the steps, recording each in ``prepare_run``. A step that is
already done (the posting is parsed, an assessment exists) is skipped, so a retry after a failure
only repeats the failed step and only that step is estimated and reserved. Two requests for the same
posting cannot both start a run. The reserved money is always released when the run ends.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Engine, text

from jobagent.core.pricing import PriceTable
from jobagent.llm.base import LLMError, LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.retrieval.compat import EmbeddingMismatchError
from jobagent.retrieval.embedder import Embedder, EmbedderError
from jobagent.services import assess as assess_service
from jobagent.services import budget, jd
from jobagent.services import resume as resume_service
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.repos import fit as fit_repo
from jobagent.storage.repos import jd as jd_repo
from jobagent.storage.repos import prepare as repo

log = logging.getLogger("jobagent.prepare")

STEPS = ("parse", "assess", "resume")
STALE_AFTER = timedelta(hours=2)  # a run that has not finished by then died with its process

# The budget's step names (services.budget.FLOW_STEPS) that each run step spends.
_BUDGET_STEPS = {
    "parse": ("parse_jd",),
    "assess": ("judge_requirements", "assessment_summary"),
    "resume": ("resume_draft", "claim_judge"),
}


class PrepareError(Exception):
    """A request that is refused; ``code`` is stable for the API, the message says what to do."""

    code = "prepare_refused"
    status = 409

    def __init__(self, message: str, *, estimate_usd: Decimal | None = None) -> None:
        super().__init__(message)
        self.estimate_usd = estimate_usd


class NotShortlistedError(PrepareError):
    code = "not_shortlisted"


class NoJDError(PrepareError):
    code = "no_jd"


class AlreadyRunningError(PrepareError):
    code = "already_running"


class NeedsConfirmationError(PrepareError):
    code = "needs_confirmation"


class OverBudgetError(PrepareError):
    code = "over_budget"
    status = 402


class PostingNotFoundError(PrepareError, LookupError):
    code = "not_found"
    status = 404


@dataclass(frozen=True, slots=True)
class StepStatus:
    step: str
    status: str
    error: str | None


@dataclass(frozen=True, slots=True)
class PrepareStatus:
    run_id: int | None
    state: str  # none | running | needs_input | failed | done
    steps: tuple[StepStatus, ...] = ()
    estimate_usd: Decimal = Decimal("0")
    resume_version_id: int | None = None
    reservation_id: int | None = field(default=None, repr=False)


def _state(rows: list[repo.StepRow]) -> str:
    if not rows:
        return "none"
    statuses = {r.status for r in rows}
    if "failed" in statuses:
        return "failed"
    if "needs_input" in statuses:
        return "needs_input"
    if statuses & {"pending", "running"}:
        return "running"
    return "done"


def _status(rows: list[repo.StepRow]) -> PrepareStatus:
    if not rows:
        return PrepareStatus(None, "none")
    resume_id = next((r.resume_version_id for r in rows if r.resume_version_id), None)
    return PrepareStatus(
        rows[0].run_id,
        _state(rows),
        tuple(StepStatus(r.step, r.status, r.error) for r in rows),
        rows[0].estimate_usd,
        resume_id,
        rows[0].reservation_id,
    )


def status(engine: Engine, posting_id: int, *, now: datetime) -> PrepareStatus:
    """The latest run of the posting. A run that never finished and is old is reported failed."""
    with engine.begin() as conn:
        rows = repo.latest_run(conn, posting_id)
        if rows and _state(rows) == "running" and now - rows[0].created_at > STALE_AFTER:
            repo.fail_unfinished(
                conn, rows[0].run_id, error="interrupted: the run never finished", now=now
            )
            rows = repo.latest_run(conn, posting_id)
    return _status(rows)


def remaining_steps(engine: Engine, posting_id: int) -> list[str]:
    """The steps that still have to be done: parse (unless the posting is parsed), assess (unless
    an assessment exists) and always the resume draft."""
    with engine.connect() as conn:
        posting = jd_repo.get_posting(conn, posting_id)
        has_assessment = fit_repo.latest_assessment_id(conn, posting_id) is not None
    steps = []
    if posting is None or posting.jd_parse_status != "parsed":
        steps.append("parse")
    if not has_assessment:
        steps.append("assess")
    steps.append("resume")
    return steps


def estimate(llm: LLMSettings, steps: list[str]) -> Decimal:
    return estimate_names(llm, {n for s in steps for n in _BUDGET_STEPS[s]})


def estimate_names(llm: LLMSettings, names: set[str]) -> Decimal:
    """Worst-case USD of the named budget steps (see ``budget.FLOW_STEPS``)."""
    chosen = tuple(s for s in budget.FLOW_STEPS if s.name in names)
    return budget.estimate_prepare(PriceTable.with_overrides(llm.price_overrides), llm, chosen)


@dataclass(frozen=True, slots=True)
class Forecast:
    """What starting a run now would cost and whether it would be allowed (nothing is reserved)."""

    steps: tuple[str, ...]  # the steps that would run (the rest are already done)
    estimate_usd: Decimal
    estimate_tokens: int
    outcome: str  # ok | needs_confirmation | over_budget
    usage: budget.Usage

    @property
    def run_number(self) -> int:
        return self.usage.runs_started + 1


def forecast(
    settings: Settings, llm: LLMSettings, engine: Engine, posting_id: int, *, now: datetime
) -> Forecast:
    """The estimate ``begin`` would reserve, and the answer it would give, as a read."""
    with engine.connect() as conn:
        if jd_repo.get_posting(conn, posting_id) is None:
            raise PostingNotFoundError(f"no job posting with id {posting_id}")
    todo = remaining_steps(engine, posting_id)
    names = {n for s in todo for n in _BUDGET_STEPS[s]}
    chosen = tuple(s for s in budget.FLOW_STEPS if s.name in names)
    estimate_usd = estimate_names(llm, names)
    outcome, usage = budget.check(
        engine, llm, estimate_usd=estimate_usd, now=now, timezone=settings.timezone,
        posting_id=posting_id,
    )  # fmt: skip
    return Forecast(tuple(todo), estimate_usd, budget.estimate_tokens(chosen), outcome, usage)


def begin(
    settings: Settings,
    llm: LLMSettings,
    engine: Engine,
    posting_id: int,
    *,
    confirm: bool,
    jd_text: str | None,
    now: datetime,
) -> PrepareStatus:
    """Save a pasted JD, check the budget and set up a run whose steps ``execute`` will do."""
    with engine.connect() as lock:
        lock.execute(text("SELECT pg_advisory_lock(:k, :p)"), {"k": 0x6A617073, "p": posting_id})
        try:
            return _begin_locked(settings, llm, engine, posting_id, confirm, jd_text, now)
        finally:
            lock.execute(
                text("SELECT pg_advisory_unlock(:k, :p)"), {"k": 0x6A617073, "p": posting_id}
            )


def _begin_locked(
    settings: Settings,
    llm: LLMSettings,
    engine: Engine,
    posting_id: int,
    confirm: bool,
    jd_text: str | None,
    now: datetime,
) -> PrepareStatus:
    if status(engine, posting_id, now=now).state == "running":
        # checked before anything is written: a pasted JD must not replace the one a run is using
        raise AlreadyRunningError("a preparation for this posting is already running")
    with engine.begin() as conn:
        posting = jd_repo.get_posting(conn, posting_id)
        if posting is None:
            raise PostingNotFoundError(f"no job posting with id {posting_id}")
        triage = conn.execute(
            text("SELECT triage_status FROM job_posting WHERE id = :p"), {"p": posting_id}
        ).scalar_one()
        if triage != "shortlisted":
            raise NotShortlistedError("add the posting to the candidates first")
        if jd_text is not None:
            # saved before anything else, so a refusal below never loses what was pasted
            jd_repo.save_jd(conn, posting_id, jd.clean_jd(jd_text))
            posting = jd_repo.get_posting(conn, posting_id)
        if posting is None or not posting.jd_text:
            raise NoJDError("paste the full job description first")
    todo = remaining_steps(engine, posting_id)
    estimate_usd = estimate(llm, todo)
    decision = budget.reserve(
        engine, llm, estimate_usd=estimate_usd, posting_id=posting_id, confirm=confirm,
        now=now, timezone=settings.timezone,
    )  # fmt: skip
    if decision.outcome == "over_budget":
        raise OverBudgetError(
            f"this would pass today's budget (${decision.usage.budget_usd}); "
            f"estimated ${estimate_usd:.2f}, ${decision.usage.remaining_usd:.2f} left",
            estimate_usd=estimate_usd,
        )
    if decision.outcome == "needs_confirmation":
        raise NeedsConfirmationError(
            f"this is run number {decision.usage.runs_started + 1} today; confirm to continue "
            f"(estimated ${estimate_usd:.2f})",
            estimate_usd=estimate_usd,
        )
    with engine.begin() as conn:
        run_id = repo.create_run(
            conn,
            posting_id,
            [(s, "pending" if s in todo else "skipped") for s in STEPS],
            estimate_usd=estimate_usd,
            reservation_id=decision.reservation_id,
            now=now,
        )
        rows = repo.latest_run(conn, posting_id)
    assert rows[0].run_id == run_id
    return _status(rows)


def _message(exc: Exception) -> str:
    if isinstance(exc, EmbeddingMismatchError):
        return str(exc)[:500]  # model names and the rebuild command, nothing private
    if isinstance(exc, EmbedderError):
        return "the embedding service is not available"
    if isinstance(exc, LLMError):
        return f"the language model call failed ({type(exc).__name__})"
    if isinstance(exc, (resume_service.ResumeError, assess_service.AssessmentError, ValueError)):
        return str(exc)[:500]
    return f"unexpected error ({type(exc).__name__})"


def execute(
    settings: Settings,
    llm: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    engine: Engine,
    posting_id: int,
    run_id: int,
    reservation_id: int | None,
    *,
    as_of: date,
    include_private: bool,
    now: datetime,
) -> PrepareStatus:
    """Do the run's pending steps in order, recording each. Stops at the first step that fails or
    needs a person. Always releases the reserved money."""

    def record(step: str, state: str, **kw) -> None:
        with engine.begin() as conn:
            repo.set_step(conn, run_id, step, state, now=datetime.now(now.tzinfo), **kw)

    def pending(step: str) -> bool:
        with engine.connect() as conn:
            return any(
                r.step == step and r.status == "pending" for r in repo.latest_run(conn, posting_id)
            )

    try:
        for step in STEPS:
            if not pending(step):
                continue
            record(step, "running")
            try:
                outcome = _do(
                    step, settings, llm, provider, library, embedder, engine, posting_id,
                    as_of, include_private,
                )  # fmt: skip
            except Exception as exc:
                log.warning("prepare step %s failed: %s", step, type(exc).__name__)
                record(step, "failed", error=_message(exc))
                break
            state, error, resume_id = outcome
            record(step, state, error=error, resume_version_id=resume_id)
            if state != "ok":
                break
    finally:
        if reservation_id is not None:
            budget.release(engine, reservation_id, now=datetime.now(now.tzinfo))
    return status(engine, posting_id, now=datetime.now(now.tzinfo))


def _do(
    step, settings, llm, provider, library, embedder, engine, posting_id, as_of, include_private
):
    """Returns (status, error, resume_version_id) for one step."""
    if step == "parse":
        with engine.connect() as conn:
            posting = jd_repo.get_posting(conn, posting_id)
        assert posting is not None and posting.jd_text
        result = jd.submit_jd(
            settings, llm, provider, library, embedder, posting_id, posting.jd_text,
            as_of=as_of, assess=False, include_private=include_private, engine=engine,
        )  # fmt: skip
        if result.parse_status != "parsed":
            return (
                "needs_input",
                "the requirements need your review before the fit can be assessed",
                None,
            )
        return "ok", None, None
    if step == "assess":
        assess_service.assess_posting(
            settings, llm, provider, library, embedder, posting_id,
            as_of=as_of, include_private=include_private, engine=engine,
        )  # fmt: skip
        return "ok", None, None
    run = resume_service.generate_resume(
        settings, llm, provider, library, engine, posting_id,
        include_private=include_private, spend_limit=estimate(llm, ["resume"]),
    )  # fmt: skip
    if run.status == "failed":
        return "failed", (run.failure or "the resume could not be drafted")[:500], run.resume_id
    return "ok", None, run.resume_id


@contextmanager
def reserved(
    settings: Settings,
    llm: LLMSettings,
    engine: Engine,
    posting_id: int,
    names: set[str],
    *,
    confirm: bool,
    now: datetime,
) -> Iterator[Decimal]:
    """Set money aside for the named budget steps, or refuse (over budget, or confirm needed). The
    money is released when the block ends, however it ends. Yields the estimate."""
    estimate_usd = estimate_names(llm, names)
    decision = budget.reserve(
        engine, llm, estimate_usd=estimate_usd, posting_id=posting_id, confirm=confirm,
        now=now, timezone=settings.timezone,
    )  # fmt: skip
    if decision.outcome == "over_budget":
        raise OverBudgetError(
            f"this would pass today's budget (${decision.usage.budget_usd}); "
            f"estimated ${estimate_usd:.2f}, ${decision.usage.remaining_usd:.2f} left",
            estimate_usd=estimate_usd,
        )
    if decision.outcome == "needs_confirmation":
        raise NeedsConfirmationError(
            f"confirm to continue (estimated ${estimate_usd:.2f})", estimate_usd=estimate_usd
        )
    try:
        yield estimate_usd
    finally:
        if decision.reservation_id is not None:
            budget.release(engine, decision.reservation_id, now=datetime.now(now.tzinfo))


JUDGE_ONLY = {"claim_judge"}
PARSE_AND_ASSESS = {"parse_jd", "judge_requirements", "assessment_summary"}
ASSESS_ONLY = {"judge_requirements", "assessment_summary"}


def rewrite(
    settings: Settings,
    llm: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    engine: Engine,
    resume_id: int,
    posting_id: int,
    *,
    note: str | None,
    confirm: bool,
    now: datetime,
) -> resume_service.ResumeRun:
    """A rewrite spends tokens like a draft, so it goes through the same budget check and cannot
    spend more than was reserved. The request waits for the model."""
    resume_service.assert_draft_of(engine, resume_id, posting_id)  # refuse before reserving
    names = RESUME_ONLY
    with reserved(settings, llm, engine, posting_id, names, confirm=confirm, now=now) as limit:
        return resume_service.act_on_resume(
            settings, llm, provider, library, engine, resume_id, action="rewrite", note=note,
            spend_limit=limit,
        )  # fmt: skip


def edit(
    settings: Settings,
    llm: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    engine: Engine,
    resume_id: int,
    posting_id: int,
    content: dict,
    *,
    confirm: bool,
    now: datetime,
) -> resume_service.ResumeRun:
    """An edit is validated again, which calls the claim judge: it is budgeted like any LLM work."""
    resume_service.assert_draft_of(engine, resume_id, posting_id)
    with reserved(settings, llm, engine, posting_id, JUDGE_ONLY, confirm=confirm, now=now) as limit:
        return resume_service.act_on_resume(
            settings, llm, provider, library, engine, resume_id, action="edit", content=content,
            spend_limit=limit,
        )  # fmt: skip


RESUME_ONLY = {n for n in _BUDGET_STEPS["resume"]}
