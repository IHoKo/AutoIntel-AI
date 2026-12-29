"""What the API returns."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from autointel.analytics.metrics import GroupBy


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str


class Dated(BaseModel):
    # The newest complaint in the data.
    data_through: date


class Model(BaseModel):
    make: str
    model: str
    years: list[int]


class Scope(Dated):
    vehicles: list[Model]
    systems: list[str]
    max_question_chars: int


class SourceFreshness(BaseModel):
    source: str
    snapshot: str
    loaded_at: datetime
    records: int


class Freshness(Dated):
    sources: list[SourceFreshness]


class Totals(Dated):
    complaints: int
    crashes: int
    fires: int
    # None when this source has not been loaded, which is not the same as zero.
    recalls: int | None
    investigations: int | None


class Count(BaseModel):
    label: str
    value: int
    # Part of all complaints for the vehicles, when that is a fair way to compare.
    share: float | None = None


class Trend(Dated):
    months: list[Count]
    unfinished: str | None
    summary: list[str]


class Components(Dated):
    total: int
    components: list[Count]


class Estimate(BaseModel):
    count: int
    total: int
    # A 95% interval for the share.
    low: float
    high: float

    @property
    def share(self) -> float:
        return self.count / self.total if self.total else 0.0


class Timing(BaseModel):
    typical: float
    # 95% of questions were faster.
    slow: float


class SearchMethod(BaseModel):
    name: str
    top_5: Estimate
    top_10: Estimate
    reciprocal_rank: float
    timing: Timing


class Gain(BaseModel):
    """Change in the top 5 share from one method to the next."""

    before: str
    after: str
    change: float
    low: float
    high: float


class SearchPosition(BaseModel):
    question: str
    kind: str
    ranks: dict[str, int | None]


class SearchQuality(BaseModel):
    measured_at: datetime
    methods: list[SearchMethod]
    gains: list[Gain]
    questions: list[SearchPosition]


class Doubt(BaseModel):
    """A claim the judge did not fully accept."""

    question: str
    claim: str
    verdict: str
    reason: str


class AnswerQuality(BaseModel):
    measured_at: datetime
    questions: int
    failed: int
    writer: str
    judge: str
    judge_right: int
    judge_checked: int
    answered: Estimate
    declined: Estimate
    supported: Estimate
    partly: int
    unsupported: int
    facts: Estimate
    doubts: list[Doubt]
    missing_facts: list[tuple[str, str]]
    wrongly_answered: list[str]
    wrongly_declined: list[str]
    timing: Timing
    cost_per_question: float


class CountQuality(BaseModel):
    measured_at: datetime
    model: str
    right: Estimate
    # Question and what went wrong.
    wrong: list[tuple[str, str]]


class Evaluations(BaseModel):
    """None means that this test has no saved run."""

    search: SearchQuality | None
    answers: AnswerQuality | None
    counts: CountQuality | None


class Question(BaseModel):
    question: str


class Claim(BaseModel):
    text: str
    sources: list[int]
    only_owners: bool


class Source(BaseModel):
    number: int
    title: str
    date: date | None
    page: int | None
    url: str | None
    vehicles: str
    replaced_by: str | None
    quotes: list[str]


class WrittenAnswer(Dated):
    kind: Literal["written"] = "written"
    claims: list[Claim]
    missing: str
    # Every passage searched. Those without quotes were not used.
    sources: list[Source]
    vehicles: str
    removed_quotes: int
    removed_claims: int
    model: str


class CountAnswer(Dated):
    kind: Literal["count"] = "count"
    headline: str
    facts: list[str]
    trend: list[str]
    group_by: GroupBy
    rows: list[Count]
    unfinished: str | None
    notes: list[str]


class CannotCountAnswer(Dated):
    kind: Literal["cannot_count"] = "cannot_count"
    reason: str


Answer = Annotated[WrittenAnswer | CountAnswer | CannotCountAnswer, Field(discriminator="kind")]
