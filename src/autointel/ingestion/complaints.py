"""Read NHTSA complaint files and load them, one record per ODI number.

Layout: https://static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt (51 fields, April 30, 2026).
Dealer contacts, consumer city and vehicle operator are never read into a record.
"""

import hashlib
import json
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from autointel.core.settings import Scope
from autointel.ingestion.normalise import (
    ModelAliases,
    canonical_model,
    mask_personal_data,
    parse_date,
    split_component,
)
from autointel.storage.db import Connection

SOURCE = "complaints"
FIELD_COUNT = 51
MAX_BAD_LAYOUT_SHARE = 0.001
MAX_DROP_SHARE = 0.05

# Zero-based positions in the published layout.
ODINO, MAKE, MODEL, YEAR, CRASH, FAILDATE, FIRE, INJURED, DEATHS, COMPONENT = (
    1,
    3,
    4,
    5,
    *range(6, 12),
)
STATE, VIN, DATEA, LDATE, MILES, NARRATIVE = 13, 14, 15, 16, 17, 19


class IngestionError(Exception):
    """The files cannot be loaded safely. The previous data stays in place."""


@dataclass
class Complaint:
    odi_number: int
    make: str
    model: str
    model_year: int
    raw_model: str
    narrative: str
    incident_date: date | None
    received_date: date
    added_date: date | None
    crash: bool
    fire: bool
    injuries: int
    deaths: int
    mileage: int | None
    vin11: str | None
    state: str | None
    components: set[str] = field(default_factory=set)

    def facts(self) -> dict[str, Any]:
        """Everything except components, which vary between rows of one complaint."""
        return {k: v for k, v in vars(self).items() if k != "components"}

    def content_hash(self) -> str:
        content = {**self.facts(), "components": sorted(self.components)}
        return hashlib.sha256(json.dumps(content, default=str).encode()).hexdigest()


@dataclass
class Rejection:
    file_name: str
    line_number: int
    reason: str


@dataclass
class ParseResult:
    complaints: dict[int, Complaint] = field(default_factory=dict)
    rejections: list[Rejection] = field(default_factory=list)
    rows: int = 0
    bad_layout: int = 0
    in_scope_rows: int = 0


def _count(value: str) -> int:
    return int(value.strip() or 0)


def _to_complaint(row: list[str], aliases: ModelAliases) -> Complaint:
    received = parse_date(row[LDATE])
    if received is None:
        raise ValueError("missing or invalid received date")
    make = row[MAKE].strip().upper()
    return Complaint(
        odi_number=int(row[ODINO]),
        make=make,
        model=canonical_model(make, row[MODEL], aliases),
        model_year=int(row[YEAR]),
        raw_model=row[MODEL],
        narrative=mask_personal_data(row[NARRATIVE].replace("\x00", "").strip()),
        incident_date=parse_date(row[FAILDATE]),
        received_date=received,
        added_date=parse_date(row[DATEA]),
        crash=row[CRASH] == "Y",
        fire=row[FIRE] == "Y",
        injuries=_count(row[INJURED]),
        deaths=_count(row[DEATHS]),
        mileage=int(row[MILES]) if row[MILES].strip() else None,
        vin11=row[VIN].strip() or None,
        state=row[STATE].strip() or None,
    )


def parse_lines(
    lines: Iterable[bytes],
    file_name: str,
    scope: Scope,
    aliases: ModelAliases,
    result: ParseResult,
) -> None:
    """Add one file's in-scope complaints to the result, merging repeated rows."""
    for line_number, line in enumerate(lines, start=1):
        result.rows += 1
        row = line.decode("utf-8", errors="replace").rstrip("\r\n").split("\t")
        if len(row) != FIELD_COUNT:
            result.bad_layout += 1
            reason = f"expected {FIELD_COUNT} fields, found {len(row)}"
            result.rejections.append(Rejection(file_name, line_number, reason))
            continue
        year = row[YEAR].strip()
        if not (year.isdecimal() and scope.includes(row[MAKE], int(year))):
            continue
        result.in_scope_rows += 1
        try:
            complaint = _to_complaint(row, aliases)
        except ValueError as error:
            result.rejections.append(Rejection(file_name, line_number, str(error)))
            continue
        existing = result.complaints.setdefault(complaint.odi_number, complaint)
        if existing.facts() != complaint.facts():
            reason = f"conflicts with an earlier row for complaint {complaint.odi_number}"
            result.rejections.append(Rejection(file_name, line_number, reason))
            continue
        existing.components.add(split_component(row[COMPONENT])[0])


def find_files(snapshot: Path) -> list[Path]:
    """Find complaint archives by pattern, because NHTSA renames them as years pass."""
    pattern = re.compile(r"COMPLAINTS_RECEIVED_\d{4}-\d{4}\.zip")
    files = sorted(p for p in snapshot.rglob("*.zip") if pattern.fullmatch(p.name))
    if not files:
        raise IngestionError(f"no complaint files in {snapshot}")
    return files


def read_files(
    files: list[Path], scope: Scope, aliases: ModelAliases
) -> tuple[ParseResult, list[dict[str, Any]]]:
    result = ParseResult()
    lineage = []
    for path in files:
        rows_before = result.rows
        with zipfile.ZipFile(path) as archive:
            members = archive.namelist()
            if len(members) != 1:
                raise IngestionError(f"{path.name} should hold one file, found {len(members)}")
            with archive.open(members[0]) as lines:
                parse_lines(lines, path.name, scope, aliases, result)
        with path.open("rb") as raw:
            digest = hashlib.file_digest(raw, "sha256").hexdigest()
        lineage.append({"name": path.name, "sha256": digest, "rows": result.rows - rows_before})
    return result, lineage


def check_quality(result: ParseResult, previous_total: int) -> None:
    if result.bad_layout > result.rows * MAX_BAD_LAYOUT_SHARE:
        raise IngestionError(
            f"{result.bad_layout} of {result.rows} rows do not match the published layout"
        )
    total = len(result.complaints)
    if total == 0:
        raise IngestionError("no in-scope complaints found")
    if total < previous_total * (1 - MAX_DROP_SHARE):
        raise IngestionError(f"complaints fell from {previous_total} to {total}")


_COLUMNS = (
    "odi_number, make, model, model_year, raw_model, narrative, incident_date, received_date, "
    "added_date, crash, fire, injuries, deaths, mileage, vin11, state"
)


def _load(conn: Connection, result: ParseResult, run_id: int) -> dict[str, int]:
    """Write only complaints that are new or changed."""
    known: dict[int, str] = dict(
        conn.execute("SELECT odi_number, content_hash FROM complaint").fetchall()
    )
    hashes = {number: c.content_hash() for number, c in result.complaints.items()}
    pending = [c for n, c in result.complaints.items() if known.get(n) != hashes[n]]

    conn.execute("""
        CREATE TEMP TABLE staged (LIKE complaint) ON COMMIT DROP;
        ALTER TABLE staged ADD make text, ADD model text, ADD model_year smallint,
            ALTER vehicle_id DROP NOT NULL;
    """)
    copy_sql = f"COPY staged ({_COLUMNS}, content_hash, run_id) FROM STDIN"
    with conn.cursor() as cur, cur.copy(copy_sql.encode()) as copy:
        for c in pending:
            copy.write_row((*c.facts().values(), hashes[c.odi_number], run_id))
    conn.execute("""
        INSERT INTO vehicle (make, model, model_year)
        SELECT DISTINCT s.make, s.model, s.model_year FROM staged s
        WHERE NOT EXISTS (
            SELECT FROM vehicle v
            WHERE (v.make, v.model, v.model_year) = (s.make, s.model, s.model_year));
        UPDATE staged s SET vehicle_id = v.vehicle_id FROM vehicle v
        WHERE (v.make, v.model, v.model_year) = (s.make, s.model, s.model_year);
        DELETE FROM complaint c USING staged s WHERE c.odi_number = s.odi_number;
        ALTER TABLE staged DROP make, DROP model, DROP model_year;
        INSERT INTO complaint SELECT * FROM staged;
    """)
    with (
        conn.cursor() as cur,
        cur.copy(
            "COPY complaint_component (odi_number, component, system, subsystem) FROM STDIN"
        ) as copy,
    ):
        for c in pending:
            for component in sorted(c.components):
                copy.write_row((c.odi_number, *split_component(component)))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO rejected_record (run_id, file_name, line_number, reason)"
            " VALUES (%s, %s, %s, %s)",
            [(run_id, r.file_name, r.line_number, r.reason) for r in result.rejections],
        )
    updated = sum(c.odi_number in known for c in pending)
    return {
        "rows": result.rows,
        "in_scope_rows": result.in_scope_rows,
        "complaints": len(result.complaints),
        "inserted": len(pending) - updated,
        "updated": updated,
        "unchanged": len(result.complaints) - len(pending),
        "missing_from_source": len(known.keys() - result.complaints.keys()),
        "rejected": len(result.rejections),
        "incident_after_received": sum(
            c.incident_date is not None and c.incident_date > c.received_date
            for c in result.complaints.values()
        ),
    }


def ingest(conn: Connection, snapshot: Path, scope: Scope, aliases: ModelAliases) -> dict[str, int]:
    """Load a snapshot in one transaction and record the run, whether or not it succeeds."""
    row = conn.execute(
        "INSERT INTO ingestion_run (source, snapshot, status) VALUES (%s, %s, 'running')"
        " RETURNING run_id",
        (SOURCE, snapshot.name),
    ).fetchone()
    assert row is not None
    run_id: int = row[0]
    conn.commit()
    try:
        result, lineage = read_files(find_files(snapshot), scope, aliases)
        previous = conn.execute("SELECT count(*) FROM complaint").fetchone()
        assert previous is not None
        check_quality(result, previous[0])
        stats = _load(conn, result, run_id)
        conn.execute(
            "UPDATE ingestion_run SET status = 'succeeded', files = %s, stats = %s,"
            " finished_at = clock_timestamp() WHERE run_id = %s",
            (Jsonb(lineage), Jsonb(stats), run_id),
        )
        conn.commit()
    except BaseException as error:
        conn.rollback()
        conn.execute(
            "UPDATE ingestion_run SET status = 'failed', error = %s,"
            " finished_at = clock_timestamp() WHERE run_id = %s",
            (f"{type(error).__name__}: {error}"[:500], run_id),
        )
        conn.commit()
        raise
    return stats
