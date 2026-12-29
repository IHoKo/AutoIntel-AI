"""Write a computed result in words, with how it was counted and what it does not show."""

from autointel.analytics.metrics import PERIODS, Query, Result, Row, is_complete, period, run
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


def write(conn: Connection, request: Request, vehicles: str) -> list[str]:
    """Return the answer as lines of text."""
    query = request.query
    result = run(conn, query)
    noun = _NOUNS[query.measure].format(record=query.record)
    lines = [f"{result.total:,} {noun}", "", f"Vehicles: {vehicles}"]
    if query.system:
        lines.append(f"Component group: {query.system}")
    if query.word:
        lines.append(f'Text contains a word starting with "{query.word}"')
    start = query.date_from or result.first_day
    end = min(query.date_to or result.last_day, result.last_day)
    lines.append(f"Dates: {start} to {end}")

    if query.system or query.word or query.measure in ("crashes", "fires"):
        everything = run(
            conn, query._replace(system=None, word=None, measure="records", group_by="none")
        ).total
        if everything:
            share = result.total / everything
            lines.append(
                f"Share: {share:.1%} of the {everything:,} {query.record} for these vehicles"
            )
    if request.trend:
        lines += ["", *_trend(conn, query, result)]
    if result.rows:
        lines += ["", *_table(query, result)]
    return [*lines, "", *_notes(query, result)]


def _table(query: Query, result: Result) -> list[str]:
    if query.group_by in PERIODS:
        rows = result.rows[-MAX_ROWS:]
        hidden = len(result.rows) - len(rows)
        lines = [f"(the first {hidden} are not shown)"] if hidden else []
    else:
        rows = result.rows[:MAX_ROWS]
        hidden = len(result.rows) - len(rows)
        lines = []
    width = max(len(row.label) for row in rows)
    for row in rows:
        line = f"  {row.label:<{width}}  {row.value:>7,}"
        if query.group_by not in PERIODS and result.total:
            line += f"  {row.value / result.total:>6.1%}"
        elif not is_complete(row.label, query.group_by, result.last_day):
            line += "  (incomplete)"
        lines.append(line)
    if hidden and query.group_by not in PERIODS:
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
        others = run(conn, query._replace(vehicle_ids=None, system=None, word=None))
        reference = compare([row.value for row in _split(query, others)[0]], None)
        if reference.before:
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
