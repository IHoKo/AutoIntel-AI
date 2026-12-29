"""The four NHTSA sources: which fields are kept and what they mean.

Layouts are published under https://static.nhtsa.gov/odi/ffdd/ as cmpl/CMPL.txt, rcl/RCL.txt,
inv/INV.txt and tsbs/TSBS.txt. The numbers below are zero-based, so one less than NHTSA's.
"""

import re
from datetime import date

from autointel.ingestion.loader import Component, LinkTable, Parsed, Source, Vehicle
from autointel.ingestion.normalise import (
    ModelAliases,
    canonical_model,
    mask_personal_data,
    parse_date,
    split_component,
)


def _vehicle(make: str, model: str, year: str, aliases: ModelAliases) -> Vehicle:
    make = make.strip().upper()
    return Vehicle(make, canonical_model(make, model, aliases), int(year))


def _component(raw: str) -> Component:
    return Component(split_component(raw)[0])


def _required_date(value: str, name: str) -> date:
    parsed = parse_date(value)
    if parsed is None:
        raise ValueError(f"missing or invalid {name}")
    return parsed


def _optional_int(value: str) -> int | None:
    return int(value) if value.strip() else None


def campaign_number(raw: str) -> str:
    """Return the nine-character form; investigations often use the short one (25V274)."""
    match = re.fullmatch(r"(\d{2}[A-Z]\d{3})(\d{3})?", raw.strip().upper())
    if match is None:
        raise ValueError("unrecognised recall campaign number")
    return match[1] + (match[2] or "000")


COMPLAINT_COMPONENT = LinkTable("complaint_component", ("component",))


def parse_complaint(row: list[str], aliases: ModelAliases) -> Parsed:
    """Dealer contacts, consumer city and vehicle operator are deliberately left out."""
    facts = {
        "odi_number": int(row[1]),
        "vehicle_id": _vehicle(row[3], row[4], row[5], aliases),
        "raw_model": row[4],
        "narrative": mask_personal_data(row[19].strip()),
        "incident_date": parse_date(row[7]),
        "received_date": _required_date(row[16], "received date"),
        "added_date": parse_date(row[15]),
        "crash": row[6] == "Y",
        "fire": row[8] == "Y",
        "injuries": _optional_int(row[9]) or 0,
        "deaths": _optional_int(row[10]) or 0,
        "mileage": _optional_int(row[17]),
        "vin11": row[14].strip() or None,
        "state": row[13].strip() or None,
    }
    return Parsed(facts, [(COMPLAINT_COMPONENT, (_component(row[11]),))])


RECALL_VEHICLE = LinkTable(
    "recall_vehicle", ("vehicle_id", "component", "manufactured_from", "manufactured_to")
)


def parse_recall(row: list[str], aliases: ModelAliases) -> Parsed:
    facts = {
        "campaign_number": campaign_number(row[1]),
        "manufacturer": row[7].strip(),
        "mfr_campaign_number": row[5].strip() or None,
        "units_affected": _optional_int(row[11]),
        "report_received_date": _required_date(row[15], "report received date"),
        "owners_notified_date": parse_date(row[12]),
        "added_date": parse_date(row[16]),
        "influenced_by": row[13].strip() or None,
        "fmvss": row[18].strip() or None,
        "defect": row[19].strip(),
        "consequence": row[20].strip(),
        "remedy": row[21].strip(),
        "notes": row[22].strip() or None,
        "do_not_drive": row[27].strip().upper() == "YES",
        "park_outside": row[28].strip().upper() == "YES",
    }
    vehicle = _vehicle(row[2], row[3], row[4], aliases)
    link = (vehicle, _component(row[6]), parse_date(row[8]), parse_date(row[9]))
    return Parsed(facts, [(RECALL_VEHICLE, link)])


INVESTIGATION_VEHICLE = LinkTable("investigation_vehicle", ("vehicle_id", "component"))
INVESTIGATION_RECALL = LinkTable("investigation_recall", ("campaign_number",))


def parse_investigation(row: list[str], aliases: ModelAliases) -> Parsed:
    facts = {
        "action_number": row[0].strip(),
        "opened_date": _required_date(row[6], "opened date"),
        "closed_date": parse_date(row[7]),
        "subject": row[9].strip(),
        "summary": row[10].strip(),
    }
    vehicle = _vehicle(row[1], row[2], row[3], aliases)
    parsed = Parsed(facts, [(INVESTIGATION_VEHICLE, (vehicle, _component(row[4])))])
    if row[8].strip():
        parsed.links.append((INVESTIGATION_RECALL, (campaign_number(row[8]),)))
    return parsed


COMMUNICATION_VEHICLE = LinkTable("communication_vehicle", ("vehicle_id", "component"))


def parse_communication(row: list[str], aliases: ModelAliases) -> Parsed:
    facts = {
        "nhtsa_id": int(row[0]),
        "document_number": row[3].strip() or None,
        "communication_type": row[6].strip() or None,
        "communication_date": parse_date(row[4]),
        "added_date": _required_date(row[2], "added date"),
        "mfr_campaign_id": row[5].strip() or None,
        "summary": row[13].strip(),
    }
    vehicle = _vehicle(row[7], row[8], row[9], aliases)
    return Parsed(facts, [(COMMUNICATION_VEHICLE, (vehicle, _component(row[10])))])


COMPLAINTS = Source(
    name="complaints",
    file_pattern=r"COMPLAINTS_RECEIVED_\d{4}-\d{4}\.zip",
    field_count=51,
    make_index=3,
    year_index=5,
    table="complaint",
    key="odi_number",
    link_tables=(COMPLAINT_COMPONENT,),
    parse=parse_complaint,
)
RECALLS = Source(
    name="recalls",
    file_pattern=r"FLAT_RCL_POST_\d{4}\.zip",
    field_count=29,
    make_index=2,
    year_index=4,
    table="recall",
    key="campaign_number",
    link_tables=(RECALL_VEHICLE,),
    parse=parse_recall,
)
INVESTIGATIONS = Source(
    name="investigations",
    file_pattern=r"FLAT_INV\.zip",
    field_count=11,
    make_index=1,
    year_index=3,
    table="investigation",
    key="action_number",
    link_tables=(INVESTIGATION_VEHICLE, INVESTIGATION_RECALL),
    parse=parse_investigation,
)
COMMUNICATIONS = Source(
    name="communications",
    file_pattern=r"TSBS_RECEIVED_\d{4}-\d{4}\.zip",
    field_count=14,
    make_index=7,
    year_index=9,
    table="communication",
    key="nhtsa_id",
    link_tables=(COMMUNICATION_VEHICLE,),
    parse=parse_communication,
)

SOURCES = {s.name: s for s in (COMPLAINTS, RECALLS, INVESTIGATIONS, COMMUNICATIONS)}
