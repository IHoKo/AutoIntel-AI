"""Write a computed result in words, with how it was counted and what it does not show."""

from typing import NamedTuple

from autointel.analytics.metrics import (
    PERIODS,
    GroupBy,
    Query,
    Result,
    Row,
    is_complete,
    period,
    run,
)
from autointel.analytics.route import Request
from autointel.analytics.trend import WINDOW, compare
from autointel.storage.db import Connection

MAX_ROWS = 15
_NOUNS = {
    "records": "{record}",
    "crashes": "complaints reporting a crash",
    "fires": "complaints reporting a fire",
    "injuries": "injuries reported in complaints",
    "deaths": "deaths reported in complaints",
}


class Report(NamedTuple):
    headline: str
    # What was counted: vehicles, component, dates and share.
    facts: list[str]
    trend: list[str]
    group_by: GroupBy
    total: int
    rows: list[Row]
    # Set when the last row is a month, quarter or year that is not over.
    unfinished: str | None
    notes: list[str]


def build(conn: Connection, request: Request, vehicles: str) -> Report:
    query = request.query
    result = run(conn, query)
    noun = _NOUNS[query.measure].format(record=query.record)
    facts = [f"Vehicles: {vehicles}"]
    if query.system:
        facts.append(f"Component group: {query.system}")
    if query.word:
        facts.append(f'Text contains a word starting with "{query.word}"')
    start = query.date_from or result.first_day
    end = min(query.date_to or result.last_day, result.last_day)
    facts.append(f"Dates: {start} to {end}")

    if query.system or query.word or query.measure in ("crashes", "fires"):
        everything = run(
            conn, query._replace(system=None, word=None, measure="records", group_by="none")
        ).total
        if everything:
            share = result.total / everything
            facts.append(
                f"Share: {share:.1%} of the {everything:,} {query.record} for these vehicles"
            )
    unfinished = None
    if query.group_by in PERIODS:
        unfinished = next(
            (
                r.label
                for r in result.rows
                if not is_complete(r.label, query.group_by, result.last_day)
            ),
            None,
        )
    return Report(
        headline=f"{result.total:,} {noun}",
        facts=facts,
        trend=_trend(conn, query, result) if request.trend else [],
        group_by=query.group_by,
        total=result.total,
        rows=result.rows,
        unfinished=unfinished,
        notes=_notes(query, result),
    )


def write(report: Report) -> list[str]:
    """Return the report as lines of text."""
    lines = [report.headline, "", *report.facts]
    if report.trend:
        lines += ["", *report.trend]
    if report.rows:
        lines += ["", *_table(report)]
    return [*lines, "", *report.notes]


def _table(report: Report) -> list[str]:
    if report.group_by in PERIODS:
        rows = report.rows[-MAX_ROWS:]
        hidden = len(report.rows) - len(rows)
        lines = [f"(the first {hidden} are not shown)"] if hidden else []
    else:
        rows = report.rows[:MAX_ROWS]
        hidden = len(report.rows) - len(rows)
        lines = []
    width = max(len(row.label) for row in rows)
    for row in rows:
        line = f"  {row.label:<{width}}  {row.value:>7,}"
        if report.group_by not in PERIODS and report.total:
            line += f"  {row.value / report.total:>6.1%}"
        elif row.label == report.unfinished:
            line += "  (incomplete)"
        lines.append(line)
    if hidden and report.group_by not in PERIODS:
        lines.append(f"  and {hidden} more")
    return lines


def _split(query: Query, result: Result) -> tuple[list[Row], int | None]:
    dated = [row for row in result.rows if row.label != "no date"]
    complete = [row for row in dated if is_complete(row.label, "month", result.last_day)]
    unfinished = [row.value for row in dated if row not in complete]
    return complete, unfinished[0] if unfinished else None


def _trend(conn: Connection, query: Query, result: Result) -> list[str]:
    complete, unfinished = _split(query, result)
    trend = compare([row.value for row in complete], unfinished)
    if trend.direction == "too few records":
        lines = ["Trend: too few records to say."]
    else:
        change = f"{trend.after - trend.before:+,}"
        if trend.before:
            change = f"{trend.after / trend.before - 1:+.0%}"
        lines = [
            f"Trend: {trend.direction}. The last {WINDOW} complete months had {trend.after:,},"
            f" the {WINDOW} before had {trend.before:,} ({change})."
        ]
        everything = query._replace(vehicle_ids=None, system=None, word=None)
        others = run(conn, everything) if everything != query else result
        reference = compare([row.value for row in _split(query, others)[0]], None)
        if everything != query and reference.before:
            lines.append(
                "For comparison, the same number for all vehicles and problems in the data"
                f" changed {reference.after / reference.before - 1:+.0%}."
            )
    if trend.surge:
        count, usual = trend.surge
        lines.append(
            f"Unusual: {period(result.last_day, 'month')} is not over but already has {count:,},"
            f" against about {usual:,.0f} in a usual month."
        )
    return lines


def _notes(query: Query, result: Result) -> list[str]:
    notes = [f"Counted in the database, each record once. Data through {result.last_day}."]
    if query.record == "complaints":
        notes.append(
            "Complaints are unverified owner reports. Their number also depends on how many"
            " vehicles were sold, their age, and news or recalls, so it is not a failure rate."
        )
    if query.measure in ("injuries", "deaths"):
        notes.append("Entered by the person reporting, and some entries are clearly wrong.")
    if sum(row.value for row in result.rows) > result.total:
        notes.append("A record can be in several groups, so the rows add up to more than all.")
    return notes
