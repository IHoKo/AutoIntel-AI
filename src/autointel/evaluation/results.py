"""Saved test runs. The app shows these files and never starts a test itself."""

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from autointel.evaluation.answers import Result


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measured_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SearchQuestion(BaseModel):
    question: str
    kind: str
    # Position of the first correct source for each method, or None when not in the top 10.
    ranks: dict[str, int | None]


class SearchRun(Run):
    questions: list[SearchQuestion]
    # Time for each question, without the request that embeds it.
    seconds: dict[str, list[float]]


class AnswerRun(Run):
    writer: str
    prompt: str
    judge: str
    judge_prompt: str
    judge_right: int
    judge_checked: int
    writer_cost_usd: float
    judge_cost_usd: float
    # Time the writer took for each question, without the search.
    seconds: list[float]
    results: list[Result]


class CountCheck(BaseModel):
    question: str
    expect: str
    # Empty when right.
    problem: str


class CountRun(Run):
    model: str
    prompt: str
    questions: list[CountCheck]


def without_passages(results: list[Result]) -> list[Result]:
    """Drop the full source text, which is long. Its title and the quotes stay."""
    short = []
    for result in results:
        claims: list[dict[str, object]] = []
        for claim in result.claims:
            evidence = claim["evidence"]
            assert isinstance(evidence, list)
            titles = [{k: v for k, v in item.items() if k != "text"} for item in evidence]
            claims.append({**claim, "evidence": titles})
        short.append(result.model_copy(update={"claims": claims}))
    return short


def save(folder: Path, name: str, run: Run) -> Path:
    """Replace the last saved run. Older ones stay in the Git history."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    path.write_text(run.model_dump_json(indent=1) + "\n", encoding="utf-8")
    return path


def load[T: Run](folder: Path, name: str, kind: type[T]) -> T | None:
    path = folder / f"{name}.json"
    return kind.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None
