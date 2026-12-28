"""Recalls, investigations and communications. Rows are invented for the tests."""

import zipfile
from dataclasses import replace
from pathlib import Path

from autointel.core.settings import ModelYears, Scope
from autointel.ingestion.loader import Rules, Source, ingest
from autointel.ingestion.sources import COMMUNICATIONS, INVESTIGATIONS, RECALLS
from autointel.storage.db import Connection

RULES = Rules(Scope(makes=["FORD"], model_years=ModelYears(first=2021, last=2025)), {}, {})


def load(
    conn: Connection, source: Source, folder: Path, name: str, rows: list[list[str]]
) -> dict[str, int]:
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / name, "w") as target:
        target.writestr("data.txt", "".join("\t".join(row) + "\r\n" for row in rows))
    return ingest(conn, source, folder, RULES)


def recall(model: str, start: str, part: str) -> list[str]:
    return [
        "1", "25V274000", "FORD", model, "2022", "25S01", "ENGINE", "Ford Motor Company", start,
        "20220601", "V", "500", "20250601", "ODI", "Ford", "20250501", "20250502", "", "", "Defect",
        "Consequence", "Remedy", "", part, part, part, part, "Yes", "No",
    ]  # fmt: skip


def test_recall_parts_collapse_but_build_ranges_stay(conn: Connection, tmp_path: Path) -> None:
    rows = [
        recall("F-150", "", "A"),
        recall("F-150", "", "B"),
        recall("F-150", "20220101", "A"),
        recall("EDGE", "", "A"),
    ]
    name = "FLAT_RCL_POST_2010.zip"
    assert load(conn, RECALLS, tmp_path, name, rows)["records"] == 1
    count = conn.execute("SELECT count(*) FROM recall_vehicle").fetchone()
    assert count == (3,)
    flags = conn.execute("SELECT do_not_drive, park_outside, units_affected FROM recall")
    assert flags.fetchone() == (True, False, 500)
    assert load(conn, RECALLS, tmp_path, name, rows)["unchanged"] == 1


def test_investigation_can_lead_to_several_recalls(conn: Connection, tmp_path: Path) -> None:
    def row(campaign: str) -> list[str]:
        return [
            "PE25001", "FORD", "EDGE", "2022", "NONE", "Ford", "20250101", "", campaign,
            "Subject", "Summary",
        ]  # fmt: skip

    rows = [row("25V274"), row("25V275000"), row(""), row("bad")]
    stats = load(conn, INVESTIGATIONS, tmp_path, "FLAT_INV.zip", rows)
    assert (stats["records"], stats["rejected"]) == (1, 1)
    found = conn.execute("SELECT campaign_number FROM investigation_recall ORDER BY 1").fetchall()
    assert found == [("25V274000",), ("25V275000",)]


def test_component_grouping_change_applies_without_new_data(
    conn: Connection, tmp_path: Path
) -> None:
    raw = "SERVICE BRAKES, HYDRAULIC:Hose"
    rows = [
        ["1", "", "20250102", "X-1", "", "", "Other", "FORD", "EDGE", "2022", raw, "", "", "Text"]
    ]
    load(conn, COMMUNICATIONS, tmp_path, "TSBS_RECEIVED_2025-2026.zip", rows)
    query = "SELECT component, raw_system, system FROM component"
    name = "SERVICE BRAKES, HYDRAULIC"
    assert conn.execute(query).fetchall() == [(f"{name}:HOSE", name, name)]

    grouped = replace(RULES, systems={name: "SERVICE BRAKES"})
    assert ingest(conn, COMMUNICATIONS, tmp_path, grouped)["unchanged"] == 1
    assert conn.execute(query).fetchall() == [(f"{name}:HOSE", name, "SERVICE BRAKES")]
