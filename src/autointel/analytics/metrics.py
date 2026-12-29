"""Counts of distinct records. Every number shown to a user comes from here."""

import re
from datetime import date, timedelta
from typing import Literal, NamedTuple

from autointel.storage.db import Connection

Record = Literal["complaints", "recalls", "investigations", "communications"]
Measure = Literal["records", "crashes", "fires", "injuries", "deaths"]
GroupBy = Literal["none", "month", "quarter", "year", "make", "model", "model_year", "system"]


class Query(NamedTuple):
    record: Record = "complaints"
    measure: Measure = "records"
    # None means every vehicle in the data.
    vehicle_ids: list[int] | None = None
    system: str | None = None
    word: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    group_by: GroupBy = "none"


class Row(NamedTuple):
    label: str
    value: int


class Result(NamedTuple):
    total: int
    rows: list[Row]
    # Received dates in the whole source, not only in this query.
    first_day: date
    last_day: date


class _Table(NamedTuple):
    source: str
    key: str
    day: str
    components: str


_TABLES: dict[str, _Table] = {
    "complaints": _Table(
        "complaint r JOIN vehicle v USING (vehicle_id)", "r.odi_number", "r.received_date",
        "JOIN complaint_component l USING (odi_number) JOIN component p USING (component)",
    ),
    "recalls": _Table(
        "recall r JOIN recall_vehicle l USING (campaign_number) JOIN vehicle v USING (vehicle_id)",
        "r.campaign_number", "r.report_received_date", "JOIN component p USING (component)",
    ),
    "investigations": _Table(
        "investigation r JOIN investigation_vehicle l USING (action_number)"
        " JOIN vehicle v USING (vehicle_id)",
        "r.action_number", "r.opened_date", "JOIN component p USING (component)",
    ),
    "communications": _Table(
        "communication r JOIN communication_vehicle l USING (nhtsa_id)"
        " JOIN vehicle v USING (vehicle_id)",
        "r.nhtsa_id", "r.communication_date", "JOIN component p USING (component)",
    ),
}  # fmt: skip
_MEASURES: dict[str, str] = {
    "records": "1",
    "crashes": "r.crash::int",
    "fires": "r.fire::int",
    "injuries": "r.injuries",
    "deaths": "r.deaths",
}
_GROUPS: dict[str, str] = {
    "none": "''",
    "month": "to_char({day}, 'YYYY-MM')",
    "quarter": "to_char({day}, 'YYYY-\"Q\"Q')",
    "year": "to_char({day}, 'YYYY')",
    "make": "v.make",
    "model": "v.make || ' ' || v.model",
    "model_year": "v.model_year::text",
    "system": "p.system",
}
PERIODS = ("month", "quarter", "year")


def run(conn: Connection, query: Query) -> Result:
    """Count distinct records, so one with several components or vehicles counts once.

    In a breakdown, a record belongs to every group it touches, so rows can add up to more
    than the total.
    """
    if query.record != "complaints" and (query.measure != "records" or query.word):
        raise ValueError("crashes, fires, injuries, deaths and words exist only for complaints")
    table = _TABLES[query.record]
    group = _GROUPS[query.group_by].format(day=table.day)
    joins = table.components if query.system or query.group_by == "system" else ""
    conditions = ["true"]
    if query.vehicle_ids is not None:
        conditions.append("v.vehicle_id = ANY(%(vehicle_ids)s)")
    if query.system:
        conditions.append("p.system = %(system)s")
    if query.word:
        # Matches the start of a word, so "brake" finds "brakes" but not "handbrake".
        conditions.append("r.narrative ~* %(word)s")
    if query.date_from:
        conditions.append(f"{table.day} >= %(date_from)s")
    if query.date_to:
        conditions.append(f"{table.day} <= %(date_to)s")
    values = query._asdict() | {"word": rf"\m{re.escape(query.word)}" if query.word else None}
    where = " AND ".join(conditions)

    def rows(label: str) -> list[Row]:
        found = conn.execute(
            f"SELECT label, sum(value) FROM (SELECT DISTINCT {table.key} AS key, {label} AS label,"
            f" {_MEASURES[query.measure]} AS value FROM {table.source} {joins} WHERE {where}) x"
            " GROUP BY label ORDER BY sum(value) DESC, label",
            values,
        )
        return [Row(str(name) if name is not None else "no date", int(n)) for name, n in found]

    total = sum(row.value for row in rows("''"))
    grouped = [] if query.group_by == "none" else rows(group)
    bounds = conn.execute(f"SELECT min({table.day}), max({table.day}) FROM {table.source}")
    span = bounds.fetchone()
    if span is None or span[0] is None:
        raise LookupError(f"there are no {query.record} in the database")
    if query.group_by in PERIODS:
        grouped = _fill(grouped, query, *span)
    elif query.group_by == "model_year":
        grouped.sort()
    return Result(total, grouped, *span)


def period(day: date, group_by: str) -> str:
    if group_by == "year":
        return f"{day.year}"
    if group_by == "quarter":
        return f"{day.year}-Q{(day.month + 2) // 3}"
    return f"{day:%Y-%m}"


def _fill(rows: list[Row], query: Query, first: date, last: date) -> list[Row]:
    """Put periods in order and show those without any records as zero."""
    values = {row.label: row.value for row in rows if row.label != "no date"}
    if not values:
        return rows
    day = max(first, query.date_from or first).replace(day=1)
    end = min(last, query.date_to or last)
    while day <= end:
        values.setdefault(period(day, query.group_by), 0)
        day = (day + timedelta(days=32)).replace(day=1)
    ordered = sorted(values)
    start = next((i for i, label in enumerate(ordered) if values[label]), 0)
    dated = [Row(label, values[label]) for label in ordered[start:]]
    return dated + [row for row in rows if row.label == "no date"]


def is_complete(label: str, group_by: str, last_day: date) -> bool:
    """A period is complete when the data runs past its end."""
    return label != period(last_day + timedelta(days=1), group_by)
