"""Alembic environment. The database URL comes from the application settings."""

from alembic import context
from sqlalchemy import NullPool, create_engine

from autointel.core.settings import Settings

engine = create_engine(Settings().database_url.get_secret_value(), poolclass=NullPool)
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
