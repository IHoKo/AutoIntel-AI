"""Loader behaviour against a real PostgreSQL. Rows are invented for the tests."""

import zipfile
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from autointel.core.settings import ModelYears, Scope, Settings
from autointel.ingestion.complaints import IngestionError, ingest
from autointel.storage.db import Connection, connect

ROOT = Path(__file__).parents[2]
TEST_DB = "autointel_test"
SCOPE = Scope(makes=["FORD"], model_years=ModelYears(first=2021, last=2025))


@pytest.fixture
def conn(monkeypatch: pytest.MonkeyPatch) -> Iterator[Connection]:
    """A freshly migrated database, separate from the development one."""
    base = Settings().database_url.get_secret_value().rsplit("/", 1)[0]
    admin_url = base.replace("+psycopg", "") + "/postgres"
    name = sql.Identifier(TEST_DB)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(name))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    monkeypatch.setenv("DATABASE_URL", f"{base}/{TEST_DB}")
    command.upgrade(Config(ROOT / "alembic.ini"), "head")
    with connect(Settings()) as connection:
        yield connection


def row(odi: int, component: str = "ENGINE", **changes: str) -> str:
    values = {
        "make": "FORD", "model": "F-150", "year": "2022", "received": "20240105",
        "text": "Stalled. Call 555-010-1234.",
    } | changes  # fmt: skip
    fields = [""] * 51
    fields[0:12] = [
        "1", str(odi), "Ford Motor Company", values["make"], values["model"], values["year"],
        "N", "20240101", "Y", "1", "0", component,
    ]  # fmt: skip
    fields[15:18] = ["20240106", values["received"], "1200"]
    fields[19] = values["text"]
    fields[40] = "SECRET DEALER"
    fields[50] = "SECRET OPERATOR"
    return "\t".join(fields)


def snapshot(folder: Path, *rows: str) -> Path:
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / "COMPLAINTS_RECEIVED_2020-2024.zip", "w") as archive:
        archive.writestr("complaints.txt", "\r\n".join(rows) + "\r\n")
    return folder


def scalar(conn: Connection, query: str) -> object:
    result = conn.execute(query.encode()).fetchone()
    assert result is not None
    return result[0]


def test_load_collapses_rows_and_is_repeatable(conn: Connection, tmp_path: Path) -> None:
    folder = snapshot(
        tmp_path / "a",
        row(1, "ENGINE"),
        row(1, "STEERING"),
        row(2, model="redundant F-150"),
        row(3, make="HONDA"),
        row(4, year="9999"),
    )
    first = ingest(conn, folder, SCOPE, {})
    assert (first["complaints"], first["inserted"], first["rejected"]) == (2, 2, 0)
    assert scalar(conn, "SELECT count(*) FROM vehicle") == 1
    assert scalar(conn, "SELECT count(*) FROM complaint_component") == 3
    assert scalar(conn, "SELECT narrative FROM complaint LIMIT 1") == "Stalled. Call [PHONE]."
    assert scalar(conn, "SELECT count(*) FROM complaint c WHERE c::text LIKE '%SECRET%'") == 0

    second = ingest(conn, folder, SCOPE, {})
    assert (second["inserted"], second["updated"], second["unchanged"]) == (0, 0, 2)


def test_changed_complaint_replaces_components(conn: Connection, tmp_path: Path) -> None:
    ingest(conn, snapshot(tmp_path / "a", row(1, "ENGINE"), row(2)), SCOPE, {})
    stats = ingest(conn, snapshot(tmp_path / "b", row(1, "STEERING"), row(2)), SCOPE, {})
    assert (stats["updated"], stats["unchanged"]) == (1, 1)
    query = "SELECT string_agg(component, ',') FROM complaint_component WHERE odi_number = 1"
    assert scalar(conn, query) == "STEERING"


def test_bad_rows_are_rejected_with_a_reason(conn: Connection, tmp_path: Path) -> None:
    folder = snapshot(tmp_path / "a", row(1), row(2, received=""), row(1, text="Different"))
    assert ingest(conn, folder, SCOPE, {})["rejected"] == 2
    lines = "SELECT array_agg(line_number ORDER BY line_number) FROM rejected_record"
    assert scalar(conn, lines) == [2, 3]


@pytest.mark.parametrize("replacement", [["only\tthree\tfields"], [row(1)]])
def test_unsafe_file_keeps_previous_data(
    conn: Connection, tmp_path: Path, replacement: list[str]
) -> None:
    ingest(conn, snapshot(tmp_path / "a", *(row(n) for n in range(1, 11))), SCOPE, {})
    with pytest.raises(IngestionError):
        ingest(conn, snapshot(tmp_path / "b", *replacement), SCOPE, {})
    assert scalar(conn, "SELECT count(*) FROM complaint") == 10
    assert scalar(conn, "SELECT status FROM ingestion_run ORDER BY run_id DESC LIMIT 1") == "failed"
