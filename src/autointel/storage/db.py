"""PostgreSQL connections."""

from typing import Any

import psycopg

from autointel.core.settings import Settings

Connection = psycopg.Connection[tuple[Any, ...]]


def connect(settings: Settings) -> Connection:
    """Open a connection, accepting the SQLAlchemy-style URL that Alembic uses."""
    url = settings.database_url.get_secret_value()
    return psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://", 1))
