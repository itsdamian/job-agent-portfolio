"""The llm_call table: one row per language-model call. Functions take a Connection; callers
own the transaction."""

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
