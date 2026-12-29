"""Baseline answer: give the closest passages to a model, then check what it returns."""

import json
from typing import NamedTuple

from autointel.answering.citations import Claim, check
from autointel.core.settings import AnsweringConfig
from autointel.llm.writer import Reply, Writer
from autointel.retrieval.dense import Hit
from autointel.retrieval.sources import Source, describe
from autointel.storage.db import Connection


class AnswerError(Exception):
    """The model gave nothing usable, which is different from missing evidence."""


class Answer(NamedTuple):
    claims: list[Claim]
    missing: str
    passages: list[tuple[Hit, Source]]
    rejected_claims: int
    rejected_quotes: int
    model: str
    cost_usd: float


def build_input(question: str, passages: list[tuple[Hit, Source]]) -> str:
    """Send passages as JSON, so their text cannot be mistaken for the surrounding structure."""
    items = []
    for number, (hit, source) in enumerate(passages, start=1):
        item: dict[str, object] = {
            "passage": number,
            "source": source.title,
            "date": str(source.date) if source.date else None,
            "vehicles": source.vehicles,
            "text": hit.text,
        }
        if source.replaced_by:
            item["replaced_by"] = source.replaced_by
        items.append(item)
    return json.dumps({"question": question, "passages": items}, ensure_ascii=False)


def _record(conn: Connection, writer: Writer, config: AnsweringConfig, reply: Reply) -> float:
    cost = (
        reply.input_tokens * config.input_price + reply.output_tokens * config.output_price
    ) / 1e6
    conn.execute(
        "INSERT INTO llm_call (purpose, model, prompt, outcome, input_tokens, output_tokens,"
        " cost_usd, latency_ms) VALUES ('answer', %s, %s, %s, %s, %s, %s, %s)",
        (
            writer.model,
            config.prompt,
            reply.outcome,
            reply.input_tokens,
            reply.output_tokens,
            cost,
            reply.latency_ms,
        ),
    )
    conn.commit()
    return cost


def answer(
    conn: Connection,
    writer: Writer,
    question: str,
    hits: list[Hit],
    config: AnsweringConfig,
    instructions: str,
) -> Answer:
    if not hits:
        return Answer([], "No passages are indexed.", [], 0, 0, writer.model, 0.0)
    passages = [(hit, describe(conn, hit)) for hit in hits]
    reply = writer.write(instructions, build_input(question, passages))
    cost = _record(conn, writer, config, reply)
    if reply.draft is None:
        raise AnswerError(f"the model's reply was {reply.outcome}")
    checked = check(reply.draft, [hit.text for hit in hits])
    return Answer(
        claims=checked.claims,
        missing=reply.draft.missing.strip(),
        passages=passages,
        rejected_claims=checked.rejected_claims,
        rejected_quotes=checked.rejected_quotes,
        model=writer.model,
        cost_usd=cost,
    )
