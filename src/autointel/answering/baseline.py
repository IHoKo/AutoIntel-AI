"""Baseline answer: give the closest passages to a model, then check what it returns."""

import json
from typing import NamedTuple

from autointel.answering.citations import Claim, check
from autointel.answering.draft import Draft
from autointel.core.settings import AnsweringConfig
from autointel.llm.calls import record
from autointel.llm.structured import Model, Reply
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
    seconds: float = 0.0

    def only_owners(self, claim: Claim) -> bool:
        """Tell whether a claim rests on complaints alone, which nobody has verified."""
        kinds = {self.passages[quote.passage - 1][0].source_type for quote in claim.quotes}
        return kinds == {"complaint"}

    def quotes(self) -> dict[int, list[str]]:
        """Return each cited passage number with its quotes, without repeats."""
        found: dict[int, dict[str, None]] = {}
        for claim in self.claims:
            for quote in claim.quotes:
                found.setdefault(quote.passage, {})[quote.text] = None
        return {number: list(texts) for number, texts in found.items()}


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


def complete(
    conn: Connection,
    model: str,
    config: AnsweringConfig,
    passages: list[tuple[Hit, Source]],
    reply: Reply[Draft],
) -> Answer:
    """Record the call, then keep only claims whose quotes are really in the passages."""
    cost = record(
        conn, "answer", model, config.prompt, reply, config.input_price, config.output_price
    )
    if reply.content is None:
        raise AnswerError(f"the model's reply was {reply.outcome}")
    checked = check(reply.content, [hit.text for hit, _ in passages])
    return Answer(
        claims=checked.claims,
        missing=reply.content.missing.strip(),
        passages=passages,
        rejected_claims=checked.rejected_claims,
        rejected_quotes=checked.rejected_quotes,
        model=model,
        cost_usd=cost,
        seconds=reply.latency_ms / 1000,
    )


def answer(
    conn: Connection,
    writer: Model[Draft],
    question: str,
    hits: list[Hit],
    config: AnsweringConfig,
    instructions: str,
) -> Answer:
    if not hits:
        return Answer([], "No passages are indexed.", [], 0, 0, writer.model, 0.0)
    passages = [(hit, describe(conn, hit)) for hit in hits]
    reply = writer.ask(instructions, build_input(question, passages))
    return complete(conn, writer.model, config, passages, reply)
