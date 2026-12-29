"""Turn a counting question into a fixed query. The model fills in a form, never a number."""

import json
from datetime import date
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict

from autointel.analytics.metrics import GroupBy, Measure, Query, Record
from autointel.retrieval.vehicles import Vehicle, VehicleFinder
from autointel.storage.db import Connection


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["count", "text"]
    record: Record
    measure: Measure
    system: str | None
    word: str | None
    date_from: date | None
    date_to: date | None
    group_by: GroupBy
    trend: bool
    vehicles: list[str]
    unsupported: str


class CannotCount(Exception):
    """The question asks for something the queries cannot answer correctly."""


class Request(NamedTuple):
    query: Query
    trend: bool
    vehicles: list[Vehicle]


def list_systems(conn: Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT system FROM component ORDER BY system")
    return [row[0] for row in rows]


def build_input(question: str, systems: list[str], data_through: date) -> str:
    return json.dumps(
        {"question": question, "systems": systems, "data_through": str(data_through)},
        ensure_ascii=False,
    )


def check(form: Form, question: str, finder: VehicleFinder, systems: list[str]) -> Request:
    """Accept the form only if every condition is known. A dropped one gives a wrong number."""
    vehicles = finder.find(question, exact=True, names=form.vehicles)
    for name in form.vehicles:
        # Every vehicle named must be part of the count, or the number would be misleading.
        if not set(finder.find(name, exact=True, names=[name])) & set(vehicles):
            raise CannotCount(f"{name} is not in the data, or can't be combined with the others.")
    if form.unsupported.strip():
        raise CannotCount(f"I can't filter or calculate by: {form.unsupported.strip()}.")
    if form.system is not None and form.system not in systems:
        raise CannotCount(f"{form.system} is not a component group in the data.")
    if form.record != "complaints" and (form.measure != "records" or form.word):
        raise CannotCount("Crashes, fires, injuries, deaths and words exist only for complaints.")
    if form.date_from and form.date_to and form.date_from > form.date_to:
        raise CannotCount("The start date is after the end date.")
    query = Query(
        record=form.record,
        measure=form.measure,
        vehicle_ids=[v.vehicle_id for v in vehicles] if vehicles else None,
        system=form.system,
        word=form.word.strip() if form.word and form.word.strip() else None,
        date_from=form.date_from,
        date_to=form.date_to,
        group_by="month" if form.trend else form.group_by,
    )
    return Request(query, form.trend, vehicles)
