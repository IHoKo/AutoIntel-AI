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
