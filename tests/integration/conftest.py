"""A real PostgreSQL database and helpers for writing small NHTSA-style archives."""

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from autointel.core.settings import Settings
from autointel.storage.db import Connection, connect

ROOT = Path(__file__).parents[2]
TEST_DB = "autointel_test"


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


@pytest.fixture
def stored(conn: Connection) -> Connection:
    """Three vehicles with three complaints and a recall."""
    conn.execute("""
        INSERT INTO ingestion_run (source, snapshot, status) VALUES ('x', 'x', 'succeeded');
        INSERT INTO vehicle (make, model, model_year) VALUES
            ('FORD', 'EDGE', 2022), ('FORD', 'BRONCO', 2021), ('TOYOTA', 'TACOMA', 2021);
        INSERT INTO component VALUES ('ENGINE', 'ENGINE', 'ENGINE', NULL),
            ('ENGINE:FAN', 'ENGINE', 'ENGINE', 'FAN'), ('STEERING', 'STEERING', 'STEERING', NULL);
        INSERT INTO complaint SELECT n, vehicle_id, model, narrative, NULL, day, NULL,
            crash, false, injuries, 0, NULL, NULL, NULL, 'h',
            (SELECT max(run_id) FROM ingestion_run)
        FROM (VALUES
            (1, 'EDGE', 'The brakes failed', date '2024-01-10', true, 2),
            (2, 'EDGE', 'Handbrake is fine', date '2024-03-05', false, 0),
            (3, 'BRONCO', '100% dead (engine)', date '2024-03-15', true, 1)
        ) AS c (n, model, narrative, day, crash, injuries) JOIN vehicle USING (model);
        INSERT INTO complaint_component VALUES
            (1, 'ENGINE'), (1, 'ENGINE:FAN'), (1, 'STEERING'), (2, 'STEERING'), (3, 'ENGINE');
        INSERT INTO recall SELECT '24V001000', 'Ford', NULL, NULL, date '2024-02-01', NULL, NULL,
            NULL, NULL, 'd', 'c', 'r', NULL, false, false, 'h', max(run_id) FROM ingestion_run;
        INSERT INTO recall_vehicle
            SELECT '24V001000', vehicle_id, 'ENGINE', NULL, NULL FROM vehicle WHERE make = 'FORD';
    """)
    conn.commit()
    return conn
