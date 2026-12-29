"""Score written answers: are claims supported, are the facts there, does it decline rightly?"""

import json
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from pathlib import Path
from typing import Literal, NamedTuple, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from autointel.answering.baseline import Answer, AnswerError, build_input, complete
from autointel.answering.draft import Draft
from autointel.core.settings import AnsweringConfig, EvaluationConfig
from autointel.llm.calls import record
from autointel.llm.structured import Model, Reply
from autointel.retrieval.dense import Hit
from autointel.retrieval.sources import Source, describe
from autointel.storage.db import Connection

Verdict = Literal["supported", "partly", "unsupported"]


class AnswerQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    expect: Literal["answer", "decline"]
    facts: list[str] = []
    sources: list[str] = []

    @model_validator(mode="after")
    def check_facts(self) -> Self:
        if (self.expect == "answer") != bool(self.facts and self.sources):
            raise ValueError("only answerable questions need facts and sources")
        return self


class JudgeCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    vehicles: str
    text: str
    claim: str
    supported: bool


class ClaimVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: int
    reason: str
    verdict: Verdict


class FactVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact: int
    stated: bool


class Judgement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[ClaimVerdict]
    facts: list[FactVerdict]


class Result(BaseModel):
    """One question with its answer and verdicts, saved so that a person can review it."""

    question: str
    expect: str
    source_found: bool | None = None
    claims: list[dict[str, object]] = Field(default_factory=list)
    facts: list[dict[str, object]] = Field(default_factory=list)
    missing: str = ""
    error: str = ""


# Claims with their evidence, and the facts expected.
Item = tuple[list[dict[str, object]], list[str]]


class OverBudget(Exception):
    pass


def load[T: BaseModel](path: Path, kind: type[T]) -> list[T]:
    return TypeAdapter(list[kind]).validate_python(  # type: ignore[valid-type]
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )


class Judge:
    """Asks the stronger model for verdicts, in parallel, within a budget."""

    def __init__(
        self,
        conn: Connection,
        model: Model[Judgement],
        config: EvaluationConfig,
        instructions: str,
    ) -> None:
        self._conn = conn
        self._model = model
        self._config = config
        self._instructions = instructions
        self.cost = 0.0

    def judge(self, items: list[Item]) -> list[Judgement | str]:
        """Return a judgement for each item, or the reason why there is none."""
        found: list[Judgement | str] = []
        with ThreadPoolExecutor(self._config.workers) as pool:
            for group in batched(items, self._config.workers):
                if self.cost >= self._config.max_cost:
                    raise OverBudget(f"stopped after ${self.cost:.2f}")
                replies = list(pool.map(self._ask, group))
                for reply in replies:
                    self.cost += record(
                        self._conn, "judge", self._model.model, self._config.judge_prompt, reply,
                        self._config.input_price, self._config.output_price,
                    )  # fmt: skip
                for (claims, facts), reply in zip(group, replies, strict=True):
                    found.append(_complete_judgement(reply, len(claims), len(facts)))
        return found

    def _ask(self, item: Item) -> Reply[Judgement]:
        claims, facts = item
        content = {
            "claims": [{"claim": n, **claim} for n, claim in enumerate(claims, start=1)],
            "facts": [{"fact": n, "text": fact} for n, fact in enumerate(facts, start=1)],
        }
        return self._model.ask(self._instructions, json.dumps(content, ensure_ascii=False))


def _complete_judgement(reply: Reply[Judgement], claims: int, facts: int) -> Judgement | str:
    """Accept a judgement only if it covers every claim and fact exactly once."""
    if reply.content is None:
        return f"the judge's reply was {reply.outcome}"
    judgement = reply.content
    if sorted(c.claim for c in judgement.claims) != list(range(1, claims + 1)):
        return "the judge did not give one verdict for each claim"
    if sorted(f.fact for f in judgement.facts) != list(range(1, facts + 1)):
        return "the judge did not give one verdict for each fact"
    judgement.claims.sort(key=lambda c: c.claim)
    judgement.facts.sort(key=lambda f: f.fact)
    return judgement


def check_judge(judge: Judge, checks: list[JudgeCheck]) -> list[tuple[JudgeCheck, ClaimVerdict]]:
    """Give the judge claims whose verdict is already known."""
    items: list[Item] = []
    for group in batched(checks, 4):
        claims: list[dict[str, object]] = []
        for check in group:
            shown = {"source": check.source, "vehicles": check.vehicles, "text": check.text}
            claims.append({"text": check.claim, "evidence": [shown]})
        items.append((claims, []))
    verdicts = []
    for judgement in judge.judge(items):
        if isinstance(judgement, str):
            raise ValueError(judgement)
        verdicts += judgement.claims
    return list(zip(checks, verdicts, strict=True))


def claim_items(answer: Answer) -> list[dict[str, object]]:
    """Show the judge the full passages, not only the quotes, so that context counts."""
    items: list[dict[str, object]] = []
    for claim in answer.claims:
        evidence = []
        for number in dict.fromkeys(quote.passage for quote in claim.quotes):
            hit, source = answer.passages[number - 1]
            evidence.append(_evidence(hit, source))
        items.append({"text": claim.text, "evidence": evidence})
    return items


def _evidence(hit: Hit, source: Source) -> dict[str, object]:
    item: dict[str, object] = {
        "source": source.title,
        "date": str(source.date) if source.date else None,
        "vehicles": source.vehicles,
        "text": hit.text,
    }
    if source.replaced_by:
        item["replaced_by"] = source.replaced_by
    return item


def write_answers(
    conn: Connection,
    writer: Model[Draft],
    config: AnsweringConfig,
    instructions: str,
    found: Iterable[tuple[str, list[Hit]]],
    workers: int,
) -> Iterator[Answer | AnswerError]:
    prepared = [(q, [(hit, describe(conn, hit)) for hit in hits]) for q, hits in found]
    with ThreadPoolExecutor(workers) as pool:
        replies = pool.map(lambda p: writer.ask(instructions, build_input(*p)), prepared)
        for (_, passages), reply in zip(prepared, replies, strict=True):
            try:
                yield complete(conn, writer.model, config, passages, reply)
            except AnswerError as error:
                yield error


def assess(
    questions: list[AnswerQuestion], answers: list[Answer | AnswerError], judge: Judge
) -> list[Result]:
    items = {
        i: (claim_items(answer), questions[i].facts)
        for i, answer in enumerate(answers)
        if isinstance(answer, Answer) and answer.claims
    }
    verdicts = dict(zip(items, judge.judge(list(items.values())), strict=True))
    results = []
    for i, (question, answer) in enumerate(zip(questions, answers, strict=True)):
        result = Result(question=question.question, expect=question.expect)
        results.append(result)
        if isinstance(answer, AnswerError):
            result.error = str(answer)
            continue
        keys = {hit.source_key for hit, _ in answer.passages}
        result.source_found = bool(keys & set(question.sources)) if question.sources else None
        result.missing = answer.missing
        judgement = verdicts.get(i)
        if isinstance(judgement, str):
            result.error = judgement
            continue
        result.facts = [{"fact": fact, "stated": False} for fact in question.facts]
        if judgement is None:
            continue
        for claim, item, verdict in zip(answer.claims, items[i][0], judgement.claims, strict=True):
            quotes = [quote.text for quote in claim.quotes]
            decided = {"verdict": verdict.verdict, "reason": verdict.reason}
            result.claims.append({**item, "quotes": quotes, **decided})
        for fact, stated in zip(result.facts, judgement.facts, strict=True):
            fact["stated"] = stated.stated
    return results


class Summary(NamedTuple):
    answered: tuple[int, int]
    declined: tuple[int, int]
    supported: tuple[int, int]
    partly: tuple[int, int]
    unsupported: tuple[int, int]
    facts: tuple[int, int]
    failed: tuple[int, int]


def summarise(results: list[Result]) -> Summary:
    """Each value is (count, out of how many). Questions that failed are counted separately."""
    failed = sum(bool(r.error) for r in results)
    total = len(results)
    results = [r for r in results if not r.error]
    answerable = [r for r in results if r.expect == "answer"]
    other = [r for r in results if r.expect == "decline"]
    verdicts = [claim["verdict"] for r in results for claim in r.claims]
    facts = [fact["stated"] for r in answerable for fact in r.facts]
    return Summary(
        answered=(sum(bool(r.claims) for r in answerable), len(answerable)),
        declined=(sum(not r.claims for r in other), len(other)),
        supported=(verdicts.count("supported"), len(verdicts)),
        partly=(verdicts.count("partly"), len(verdicts)),
        unsupported=(verdicts.count("unsupported"), len(verdicts)),
        facts=(sum(map(bool, facts)), len(facts)),
        failed=(failed, total),
    )
