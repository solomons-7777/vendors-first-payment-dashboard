"""Alembic environment. Migrations always run as the owner role."""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine, pool

import backend.config  # noqa: F401  (loads backend/.env)

config = context.config

# Tests pass the URL and role through config.attributes; the CLI uses env vars.
db_url = config.attributes.get("db_url") or os.environ.get("DATABASE_ADMIN_URL")
if not db_url:
    raise RuntimeError("DATABASE_ADMIN_URL is not set. See backend/.env.example.")

app_db_role = config.attributes.get("app_db_role") or os.environ.get("APP_DB_ROLE", "vf_app")
config.attributes["app_db_role"] = app_db_role


def run_migrations_online() -> None:
    engine = create_engine(db_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Offline migrations are not supported.")

run_migrations_online()
