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
