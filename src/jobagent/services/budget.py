"""The daily budget guard for "prepare application" runs (spec R10.10, plan F3).

Before a run starts: ``reserve`` checks today's spend, the money already set aside by runs in
progress and this run's estimate against the daily budget, and counts how many runs started
today. The check and the reservation happen in ONE transaction under an advisory lock, so two
requests cannot both pass when only one fits. When the run ends, ``release`` frees what was
set aside (the real cost is already in llm_call by then).

The budget is a hard cap: ``confirm`` does not raise it. The run count is a speed bump: from
the N+1th run of the day on, the caller must send ``confirm=True``.

Reserved money and the cost of the run's own finished calls are both counted while it runs,
so the guard is deliberately a little too careful, never too loose.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Engine

from jobagent.agents.claim import JudgeConfigError, choose_judge
from jobagent.core.pricing import PriceTable
from jobagent.settings import LLMSettings
from jobagent.storage.repos import budget as budget_repo
from jobagent.storage.repos import llm_call as llm_call_repo

# Re-exported: the api layer may import services but not storage.
PurposeTotal = llm_call_repo.PurposeTotal

Outcome = Literal["ok", "needs_confirmation", "over_budget"]


@dataclass(frozen=True, slots=True)
class Usage:
    """Today (in the configured time zone) against the limits."""

    day_start: datetime
    day_end: datetime
    spent_usd: Decimal  # llm_call rows of the day
    reserved_usd: Decimal  # set aside by runs still in progress (not older than the TTL)
    runs_started: int
    budget_usd: Decimal
    confirm_after: int

    @property
    def remaining_usd(self) -> Decimal:
        return max(self.budget_usd - self.spent_usd - self.reserved_usd, Decimal("0"))


@dataclass(frozen=True, slots=True)
class Decision:
    outcome: Outcome
    estimate_usd: Decimal
    usage: Usage
    reservation_id: int | None = None  # set only when outcome is "ok"


def day_window(now: datetime, timezone: str) -> tuple[datetime, datetime]:
    """[start, end) of the local day containing ``now``, as aware datetimes."""
    zone = ZoneInfo(timezone)
    local = now.astimezone(zone)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    # Local midnight to local midnight: not "+24h", which is wrong on a daylight-saving day.
    end = (start + timedelta(days=1)).replace(tzinfo=None).replace(tzinfo=zone)  # wall clock
    return start, end


# A run that never says it finished (the process died) stops holding money after this long, so
# one crash cannot block the budget for the rest of the day. It is not tied to the calendar
# day, so a run that straddles midnight keeps its hold. A run takes minutes, not hours.
RESERVATION_TTL = timedelta(hours=2)


def _usage(conn, llm: LLMSettings, now: datetime, timezone: str) -> Usage:
    start, end = day_window(now, timezone)
    return Usage(
        day_start=start,
        day_end=end,
        spent_usd=llm_call_repo.total_cost_between(conn, start, end),
        reserved_usd=budget_repo.open_reserved(conn, now - RESERVATION_TTL),
        runs_started=budget_repo.started_between(conn, start, end),
        budget_usd=llm.daily_llm_budget_usd,
        confirm_after=llm.prepare_confirm_after,
    )


def usage_today(engine: Engine, llm: LLMSettings, *, now: datetime, timezone: str) -> Usage:
    with engine.connect() as conn:
        return _usage(conn, llm, now, timezone)


def usage_with_breakdown(
    engine: Engine, llm: LLMSettings, *, now: datetime, timezone: str
) -> tuple[Usage, list[PurposeTotal]]:
    """Today's usage and where it went, read in one snapshot so the two always agree."""
    with engine.connect() as conn:
        usage = _usage(conn, llm, now, timezone)
        return usage, llm_call_repo.totals_by_purpose(conn, usage.day_start, usage.day_end)


def reserve(
    engine: Engine,
    llm: LLMSettings,
    *,
    estimate_usd: Decimal,
    posting_id: int | None,
    confirm: bool,
    now: datetime,
    timezone: str,
) -> Decision:
    """Decide whether a run may start, and set its estimate aside if it may."""
    with engine.begin() as conn:
        budget_repo.lock(conn)  # decide and reserve as one step, one caller at a time
        usage = _usage(conn, llm, now, timezone)
        if usage.spent_usd + usage.reserved_usd + estimate_usd > usage.budget_usd:
            return Decision("over_budget", estimate_usd, usage)
        counted = budget_repo.posting_started_between(
            conn, posting_id, usage.day_start, usage.day_end
        )  # more work on a posting already counted today is not a new run
        if usage.runs_started >= usage.confirm_after and not confirm and not counted:
            return Decision("needs_confirmation", estimate_usd, usage)
        reservation_id = budget_repo.reserve(
            conn, amount_usd=estimate_usd, posting_id=posting_id, confirmed=confirm, at=now
        )
        return Decision("ok", estimate_usd, usage, reservation_id)


def check(
    engine: Engine,
    llm: LLMSettings,
    *,
    estimate_usd: Decimal,
    now: datetime,
    timezone: str,
    posting_id: int | None = None,
) -> tuple[Outcome, Usage]:
    """What ``reserve`` would answer for an unconfirmed run right now, without reserving anything
    (a read: it takes no lock and writes no row, so it is only a forecast)."""
    with engine.connect() as conn:
        usage = _usage(conn, llm, now, timezone)
        counted = budget_repo.posting_started_between(
            conn, posting_id, usage.day_start, usage.day_end
        )
    if usage.spent_usd + usage.reserved_usd + estimate_usd > usage.budget_usd:
        return "over_budget", usage
    if usage.runs_started >= usage.confirm_after and not counted:
        return "needs_confirmation", usage
    return "ok", usage


def release(engine: Engine, reservation_id: int, *, now: datetime) -> None:
    """Free the money a run set aside. Safe to call twice."""
    with engine.begin() as conn:
        budget_repo.release(conn, reservation_id, at=now)


# --- the estimate ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    model_role: Literal["main", "judge"]
    input_tokens: int
    output_tokens: int
    max_calls: int  # the most this step can make in one run (retries, revise rounds)


# Measured on the real flow (task P5b, 2026-12-15): five demo job descriptions with Sonnet
# writing and Haiku judging, two of them again with Opus writing and Sonnet judging. Per call,
# averages:
#   parse_jd             in 2.2k  out 0.6k   (short demo JDs; real ones are longer: sized up)
#   judge_requirements   in 7.6k  out 1.0k (Sonnet) / 1.5k (Opus)
#   assessment_summary   in 1.7k  out 0.3k
#   resume_draft         in 8.2k first, 9.6k when revising  out 1.2k to 2.2k
#   claim_judge          in 3.4k  out 1.7k   (up to 3.4k when a chunk has ten long bullets)
# Calls per run: a draft is written 1 to 3 times (7 when it kept failing), the judge answers 5 to 13
# times. ``max_calls`` is what one run may make; the run itself stops when it has spent what was
# reserved for it, so this is a worst case that the run enforces, not a hope. The input sizes are
# rounded up for longer descriptions than the demo ones.
# Checked again on 2026-12-28 (both models, Haiku judging) and kept: the judge was called up to 19
# times, an Opus first draft wrote up to 3.5k tokens, and one Opus run was stopped by the resume
# step's share of this estimate.
FLOW_STEPS: tuple[Step, ...] = (
    Step("parse_jd", "main", 4_000, 1_000, 2),
    Step("judge_requirements", "main", 9_000, 1_500, 2),
    Step("assessment_summary", "main", 2_500, 600, 2),
    Step("resume_draft", "main", 10_000, 2_500, 6),  # first draft, revisions and layout retries
    Step("claim_judge", "judge", 3_600, 2_000, 12),
)


def estimate_tokens(steps: tuple[Step, ...] = FLOW_STEPS) -> int:
    """Worst-case tokens (input plus output) of the same steps ``estimate_prepare`` prices."""
    return sum((step.input_tokens + step.output_tokens) * step.max_calls for step in steps)


def estimate_prepare(
    prices: PriceTable, llm: LLMSettings, steps: tuple[Step, ...] = FLOW_STEPS
) -> Decimal:
    """Worst-case USD for one "prepare application" run with the configured models."""
    try:
        judge_model = choose_judge(llm.main_model, llm.judge_model, llm.small_model).model
    except JudgeConfigError:
        judge_model = llm.small_model  # the run will refuse to start; price it anyway
    models = {"main": llm.main_model, "judge": judge_model}
    total = Decimal("0")
    for step in steps:
        per_call = prices.cost(models[step.model_role], step.input_tokens, step.output_tokens)
        total += per_call * step.max_calls
    return total
