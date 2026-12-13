"""The llm_call table: one row per language-model call. Functions take a Connection; callers
own the transaction."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Connection, func, insert, select

from jobagent.storage.tables import llm_call


def add(
    conn: Connection,
    *,
    purpose: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: Decimal,
    status: str,
    posting_id: int | None,
    prompt_label: str | None,
) -> int:
    return conn.execute(
        insert(llm_call)
        .values(
            purpose=purpose,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            status=status,
            posting_id=posting_id,
            prompt_label=prompt_label,
        )
        .returning(llm_call.c.id)
    ).scalar_one()


def total_cost_between(conn: Connection, since: datetime, until: datetime) -> Decimal:
    """USD spent by calls made in [since, until) (failed calls count too)."""
    total = conn.execute(
        select(func.coalesce(func.sum(llm_call.c.cost_usd), 0)).where(
            llm_call.c.at >= since, llm_call.c.at < until
        )
    ).scalar_one()
    return Decimal(total)


@dataclass(frozen=True, slots=True)
class PurposeTotal:
    purpose: str
    calls: int
    failed: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


def totals_by_purpose(conn: Connection, since: datetime, until: datetime) -> list[PurposeTotal]:
    """Per call site, for the calls made in [since, until), dearest first."""
    cost = func.coalesce(func.sum(llm_call.c.cost_usd), 0)
    rows = conn.execute(
        select(
            llm_call.c.purpose,
            func.count(),
            func.count().filter(llm_call.c.status == "failed"),
            func.coalesce(func.sum(llm_call.c.input_tokens), 0),
            func.coalesce(func.sum(llm_call.c.output_tokens), 0),
            cost,
        )
        .where(llm_call.c.at >= since, llm_call.c.at < until)
        .group_by(llm_call.c.purpose)
        .order_by(cost.desc(), llm_call.c.purpose)
    )
    return [PurposeTotal(p, n, f, int(i), int(o), Decimal(c)) for p, n, f, i, o, c in rows]


def cost_for_posting_since(conn: Connection, posting_id: int, since: datetime) -> Decimal:
    """USD spent by calls recorded against a posting since ``since`` (failed calls count too)."""
    total = conn.execute(
        select(func.coalesce(func.sum(llm_call.c.cost_usd), 0)).where(
            llm_call.c.posting_id == posting_id, llm_call.c.at >= since
        )
    ).scalar_one()
    return Decimal(total)
