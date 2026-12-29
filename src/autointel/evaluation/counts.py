"""Compare computed counts with reference SQL that was written separately."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from autointel.analytics.metrics import run
from autointel.analytics.route import Request
from autointel.storage.db import Connection


class CountQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    split: Literal["dev", "test"]
    expect: Literal["count", "text", "refuse"]
    sql: str = ""

    @model_validator(mode="after")
    def check_sql(self) -> Self:
        if (self.expect == "count") != bool(self.sql):
            raise ValueError("only count questions need reference SQL")
        return self


def compare(conn: Connection, item: CountQuestion, request: Request | None) -> str:
    """Return what is wrong, or an empty string."""
    if request is None:
        return "" if item.expect == "text" else "treated as a text question"
    if item.expect != "count":
        return f"counted instead: {request.query}"
    result = run(conn, request.query)
    reference = conn.execute(item.sql).fetchall()
    if len(reference[0]) == 1:
        expected = int(reference[0][0])
        return "" if result.total == expected else f"{result.total}, not {expected}"
    wanted = {str(label): int(value) for label, value in reference}
    # Periods without records are shown as zero but are absent from the reference.
    found = {row.label: row.value for row in result.rows if row.value}
    if found == wanted:
        return ""
    different = {k for k in found.keys() | wanted.keys() if found.get(k) != wanted.get(k)}
    sample = [f"{k}: {found.get(k)} not {wanted.get(k)}" for k in sorted(different)[:3]]
    return f"{len(different)} rows differ, such as {'; '.join(sample)}"
