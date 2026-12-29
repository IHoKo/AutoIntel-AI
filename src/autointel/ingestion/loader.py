"""Shared path from an NHTSA archive to PostgreSQL.

NHTSA repeats a record on several lines, once per vehicle, component or part. Each source
turns one line into a `Parsed` value; this module merges the lines that share a key, checks
the result and writes only what changed.
"""

import hashlib
import json
import re
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from psycopg import sql
from psycopg.types.json import Jsonb

from autointel.core.settings import Scope
from autointel.ingestion.normalise import ComponentSystems, ModelAliases, split_component
from autointel.storage.db import Connection

MAX_BAD_LAYOUT_SHARE = 0.001
MAX_DROP_SHARE = 0.05
_LOAD_LOCK = 7_204_001  # arbitrary; keeps two loads from writing at the same time


class IngestionError(Exception):
    """The files cannot be loaded safely. The previous data stays in place."""


class Vehicle(NamedTuple):
    make: str
    model: str
    model_year: int


class Component(NamedTuple):
    path: str


@dataclass(frozen=True)
class Rules:
    scope: Scope
    aliases: ModelAliases
    systems: ComponentSystems


@dataclass(frozen=True)
class LinkTable:
    name: str
    columns: tuple[str, ...]


Links = list[tuple[LinkTable, tuple[Any, ...]]]


class Parsed(NamedTuple):
    """One line: facts shared by every line of the record, and links that may vary."""

    facts: dict[str, Any]
    links: Links


@dataclass(frozen=True)
class Source:
    name: str
    file_pattern: str
    field_count: int
    make_index: int
    year_index: int
    table: str
    key: str
    link_tables: tuple[LinkTable, ...]
    parse: Callable[[list[str], ModelAliases], Parsed]


@dataclass
class Record:
    facts: dict[str, Any]
    links: dict[LinkTable, set[tuple[Any, ...]]] = field(default_factory=dict)

    def content_hash(self) -> str:
        links = {table.name: sorted(rows, key=str) for table, rows in self.links.items()}
        content = json.dumps([self.facts, links], default=str, sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()


class Rejection(NamedTuple):
    file_name: str
    line_number: int
    reason: str


@dataclass
class ReadResult:
    records: dict[Any, Record] = field(default_factory=dict)
    rejections: list[Rejection] = field(default_factory=list)
    files: list[dict[str, Any]] = field(default_factory=list)
    rows: int = 0
    bad_layout: int = 0
    in_scope_rows: int = 0


def find_files(source: Source, snapshot: Path) -> list[Path]:
    """Find archives by pattern, because NHTSA renames them as years pass."""
    pattern = re.compile(source.file_pattern)
    files = sorted(p for p in snapshot.rglob("*.zip") if pattern.fullmatch(p.name))
    if not files:
        raise IngestionError(f"no {source.name} files in {snapshot}")
    return files


def _read_lines(
    source: Source, lines: Iterable[bytes], file_name: str, rules: Rules, result: ReadResult
) -> None:
    for line_number, line in enumerate(lines, start=1):
        result.rows += 1
        text = line.decode("utf-8", errors="replace").rstrip("\r\n").replace("\x00", "")
        row = text.split("\t")
        if len(row) != source.field_count:
            result.bad_layout += 1
            reason = f"expected {source.field_count} fields, found {len(row)}"
            result.rejections.append(Rejection(file_name, line_number, reason))
            continue
        year = row[source.year_index].strip()
        if not (year.isdecimal() and rules.scope.includes(row[source.make_index], int(year))):
            continue
        result.in_scope_rows += 1
        try:
            facts, links = source.parse(row, rules.aliases)
        except ValueError as error:
            result.rejections.append(Rejection(file_name, line_number, str(error)))
            continue
        key = facts[source.key]
        record = result.records.setdefault(key, Record(facts))
        if record.facts != facts:
            reason = f"conflicts with an earlier row for {source.key} {key}"
            result.rejections.append(Rejection(file_name, line_number, reason))
            continue
        for table, values in links:
            record.links.setdefault(table, set()).add(values)


def read_files(source: Source, files: list[Path], rules: Rules) -> ReadResult:
    result = ReadResult()
    for path in files:
        rows_before = result.rows
        with zipfile.ZipFile(path) as archive:
            members = archive.namelist()
            if len(members) != 1:
                raise IngestionError(f"{path.name} should hold one file, found {len(members)}")
            with archive.open(members[0]) as lines:
                _read_lines(source, lines, path.name, rules, result)
        with path.open("rb") as raw:
            digest = hashlib.file_digest(raw, "sha256").hexdigest()
        result.files.append(
            {"name": path.name, "sha256": digest, "rows": result.rows - rows_before}
        )
    return result


def check_quality(source: Source, result: ReadResult, previous_total: int) -> None:
    if result.bad_layout > result.rows * MAX_BAD_LAYOUT_SHARE:
        raise IngestionError(
            f"{result.bad_layout} of {result.rows} rows do not match the published layout"
        )
    total = len(result.records)
    if total == 0:
        raise IngestionError(f"no in-scope {source.name} found")
    if total < previous_total * (1 - MAX_DROP_SHARE):
        raise IngestionError(f"{source.name} fell from {previous_total} to {total}")


def _copy(
    conn: Connection, table: str, columns: Iterable[str], rows: Iterable[Iterable[Any]]
) -> None:
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns))
    )
    with conn.cursor() as cur, cur.copy(statement) as copy:
        for row in rows:
            copy.write_row(tuple(row))


def _values(records: Iterable[Record]) -> Iterator[Any]:
    for record in records:
        yield from record.facts.values()
        for rows in record.links.values():
            for row in rows:
                yield from row


def _sync_vehicles(conn: Connection, records: list[Record]) -> dict[Vehicle, int]:
    needed = {value for value in _values(records) if isinstance(value, Vehicle)}
    query = "SELECT make, model, model_year, vehicle_id FROM vehicle"
    known = {Vehicle(*row[:3]) for row in conn.execute(query)}
    _copy(conn, "vehicle", Vehicle._fields, sorted(needed - known))
    return {Vehicle(*row[:3]): row[3] for row in conn.execute(query)}


def _sync_components(conn: Connection, records: list[Record], systems: ComponentSystems) -> None:
    """Add new components and apply the current grouping to all of them."""
    paths = {value.path for value in _values(records) if isinstance(value, Component)}
    paths |= {row[0] for row in conn.execute("SELECT component FROM component")}
    rows = []
    for path in sorted(paths):
        _, raw_system, subsystem = split_component(path)
        rows.append((path, raw_system, systems.get(raw_system, raw_system), subsystem))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO component (component, raw_system, system, subsystem)"
            " VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (component) DO UPDATE SET system = excluded.system"
            " WHERE component.system <> excluded.system",
            rows,
        )


def _write(
    conn: Connection, source: Source, result: ReadResult, rules: Rules, run_id: int
) -> dict[str, int]:
    """Replace records that are new or changed, and leave the rest alone."""
    table, key = sql.Identifier(source.table), sql.Identifier(source.key)
    known: dict[Any, str] = dict(
        conn.execute(sql.SQL("SELECT {}, content_hash FROM {}").format(key, table))
    )
    check_quality(source, result, len(known))
    hashes = {number: record.content_hash() for number, record in result.records.items()}
    pending = {n: r for n, r in result.records.items() if known.get(n) != hashes[n]}
    changed = [number for number in pending if number in known]

    vehicle_ids = _sync_vehicles(conn, list(pending.values()))
    _sync_components(conn, list(pending.values()), rules.systems)

    def resolve(value: Any) -> Any:
        if isinstance(value, Vehicle):
            return vehicle_ids[value]
        return value.path if isinstance(value, Component) else value

    conn.execute(sql.SQL("DELETE FROM {} WHERE {} = ANY(%s)").format(table, key), (changed,))
    if pending:
        columns = next(iter(pending.values())).facts
        _copy(
            conn,
            source.table,
            (*columns, "content_hash", "run_id"),
            ((*map(resolve, r.facts.values()), hashes[n], run_id) for n, r in pending.items()),
        )
    for link in source.link_tables:
        _copy(
            conn,
            link.name,
            (source.key, *link.columns),
            (
                (number, *map(resolve, row))
                for number, record in pending.items()
                for row in record.links.get(link, ())
            ),
        )
    _copy(
        conn,
        "rejected_record",
        ("run_id", *Rejection._fields),
        ((run_id, *rejection) for rejection in result.rejections),
    )
    return {
        "rows": result.rows,
        "in_scope_rows": result.in_scope_rows,
        "records": len(result.records),
        "inserted": len(pending) - len(changed),
        "updated": len(changed),
        "unchanged": len(result.records) - len(pending),
        "missing_from_source": len(known.keys() - result.records.keys()),
        "rejected": len(result.rejections),
    }


def ingest(conn: Connection, source: Source, snapshot: Path, rules: Rules) -> dict[str, int]:
    """Load a snapshot in one transaction and record the run, whether or not it succeeds."""
    row = conn.execute(
        "INSERT INTO ingestion_run (source, snapshot, status) VALUES (%s, %s, 'running')"
        " RETURNING run_id",
        (source.name, snapshot.name),
    ).fetchone()
    assert row is not None
    run_id: int = row[0]
    conn.commit()
    try:
        result = read_files(source, find_files(source, snapshot), rules)
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOAD_LOCK,))
        stats = _write(conn, source, result, rules, run_id)
        conn.execute(
            "UPDATE ingestion_run SET status = 'succeeded', files = %s, stats = %s,"
            " finished_at = clock_timestamp() WHERE run_id = %s",
            (Jsonb(result.files), Jsonb(stats), run_id),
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
