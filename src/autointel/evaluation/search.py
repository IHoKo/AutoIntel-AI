"""Score search results against a small set of questions with known answers."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, NamedTuple, Self

import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter, model_validator

from autointel.llm.embeddings import Embedder
from autointel.retrieval.dense import Hit
from autointel.storage.db import Connection

DEPTH = 10


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    split: Literal["dev", "test"]
    kind: Literal["recall", "communication", "investigation", "complaint"]
    known: bool = False
    relevant: list[str] = []
    model: str | None = None
    year: int | None = None
    mentions: str | None = None

    @model_validator(mode="after")
    def check_answer(self) -> Self:
        if self.kind == "complaint":
            if not (self.model and self.year and self.mentions) or self.relevant:
                raise ValueError("a complaint question needs only model, year and mentions")
        elif not self.relevant:
            raise ValueError("list at least one relevant record")
        return self


class Score(NamedTuple):
    questions: int
    found_in_5: float
    found_in_10: float
    reciprocal_rank: float


class CachedEmbedder:
    """Embeds all questions in one request, so every method is given the same vectors."""

    def __init__(self, embedder: Embedder, texts: list[str]) -> None:
        self.model = embedder.model
        self._vectors = dict(zip(texts, embedder.embed(texts), strict=True))

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vectors[text] for text in texts]


def load_questions(path: Path) -> list[Question]:
    return TypeAdapter(list[Question]).validate_python(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )


def relevant_keys(conn: Connection, question: Question) -> set[tuple[str, str]]:
    """Return the (kind, key) pairs that count as correct, checking that they are stored."""
    if question.kind == "complaint":
        rows = conn.execute(
            "SELECT odi_number::text FROM complaint JOIN vehicle USING (vehicle_id)"
            " WHERE model = %s AND model_year = %s AND narrative ~* %s",
            (question.model, question.year, question.mentions),
        ).fetchall()
        keys = {row[0] for row in rows}
        if not keys:
            raise LookupError(f"no complaint matches: {question.question}")
    else:
        keys = set(question.relevant)
        kinds = ["document", "communication"] if question.kind == "communication" else [
            question.kind
        ]  # fmt: skip
        stored = conn.execute(
            "SELECT DISTINCT source_key FROM passage"
            " WHERE source_type = ANY(%s) AND source_key = ANY(%s)",
            (kinds, list(keys)),
        ).fetchall()
        if absent := keys - {row[0] for row in stored}:
            raise LookupError(f"not indexed: {', '.join(sorted(absent))}")
    return {(question.kind, key) for key in keys}


def first_relevant(hits: list[Hit], correct: set[tuple[str, str]]) -> int | None:
    for rank, hit in enumerate(hits, start=1):
        kind = "communication" if hit.source_type == "document" else hit.source_type
        if (kind, hit.source_key) in correct:
            return rank
    return None


def summarise(ranks: list[int | None]) -> Score:
    total = len(ranks)
    return Score(
        questions=total,
        found_in_5=sum(r is not None and r <= 5 for r in ranks) / total,
        found_in_10=sum(r is not None and r <= 10 for r in ranks) / total,
        reciprocal_rank=sum(1 / r for r in ranks if r) / total,
    )


def rank_all(
    conn: Connection, questions: list[Question], search: Callable[[str], list[Hit]]
) -> tuple[list[int | None], list[float]]:
    """Return the position of the first correct source, and the seconds each search took."""
    ranks, seconds = [], []
    for question in questions:
        correct = relevant_keys(conn, question)
        started = time.perf_counter()
        hits = search(question.question)
        seconds.append(time.perf_counter() - started)
        ranks.append(first_relevant(hits, correct))
    return ranks, seconds
