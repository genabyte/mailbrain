"""Entorno de Alembic: usa la misma URL y los mismos PRAGMAs que la app."""

from __future__ import annotations

import os
from logging.config import fileConfig

from sqlalchemy import MetaData

from alembic import context
from app.config import get_settings
from app.db import models  # noqa: F401 - registra los modelos
from app.db.base import Base, build_engine, is_sqlite

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata: MetaData = Base.metadata


def database_url() -> str:
    return os.environ.get("MAILBRAIN_DATABASE_URL") or get_settings().database_url


def run_migrations_offline() -> None:
    url = database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Usa la conexión de la app si el arranque la inyecta; si no, abre la suya."""

    url = database_url()
    if "connection" in config.attributes:
        context.configure(
            connection=config.attributes["connection"],
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
            transactional_ddl=not is_sqlite(url),
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = build_engine(url)
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,
                compare_type=True,
                transactional_ddl=not is_sqlite(url),
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
