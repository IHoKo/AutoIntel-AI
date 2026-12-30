"""Keep a record of paid model calls."""

from typing import Literal

from autointel.llm.structured import Reply
from autointel.storage.db import Connection


def record[T](
    conn: Connection,
    purpose: str,
    model: str,
    prompt: str,
    reply: Reply[T],
    input_price: float,
    output_price: float,
) -> float:
    """Save the call and return its estimated cost in US dollars."""
    cost = (reply.input_tokens * input_price + reply.output_tokens * output_price) / 1e6
    conn.execute(
        "INSERT INTO llm_call (purpose, model, prompt, outcome, input_tokens, output_tokens,"
        " cost_usd, latency_ms) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            purpose,
            model,
            prompt,
            reply.outcome,
            reply.input_tokens,
            reply.output_tokens,
            cost,
            reply.latency_ms,
        ),
    )
    conn.commit()
    return cost


def record_lost(conn: Connection, cost: float) -> None:
    """Count a question whose connection failed: OpenAI may still have charged for it."""
    conn.rollback()
    conn.execute(
        "INSERT INTO llm_call (purpose, model, prompt, outcome, input_tokens, output_tokens,"
        " cost_usd, latency_ms) VALUES ('lost', 'unknown', '', 'incomplete', 0, 0, %s, 0)",
        (cost,),
    )
    conn.commit()


def spent(conn: Connection, period: Literal["day", "month"]) -> float:
    """Return the recorded cost since the day or month began in UTC, in US dollars."""
    row = conn.execute(
        "SELECT coalesce(sum(cost_usd), 0) FROM llm_call"
        " WHERE created_at >= date_trunc(%s, now(), 'UTC')",
        (period,),
    ).fetchone()
    return float(row[0]) if row else 0.0
