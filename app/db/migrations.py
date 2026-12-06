"""Criterio de Alembic al arrancar MailBrain.

* SQLite en memoria se deja como está: las pruebas crean el esquema con
  ``create_all`` y un engine distinto de Alembic apuntaría a otra base.
* Base nueva → ``alembic upgrade head``.
* Base legacy con todas las tablas pero sin ``alembic_version`` → ``stamp head``.
* Esquema parcial sin versión → error explícito; nunca se oculta con ``create_all``.
* Si ya hay versión → ``upgrade head`` normal, fail-fast si falla.
"""

from __future__ import annotations

import os
from pathlib import Path

from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from alembic import command
from app.config import get_settings
from app.db import models  # noqa: F401 - registra las tablas en Base.metadata
from app.db.base import Base, is_memory_sqlite

_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_INI = _ROOT / "alembic.ini"
_SCRIPTS_DIR = _ROOT / "alembic"
_DISABLED = frozenset({"0", "false", "no", "off"})


def migrations_enabled() -> bool:
    """``MAILBRAIN_RUN_MIGRATIONS=0`` desactiva Alembic en el arranque.

    La variable de entorno tiene prioridad; si no está se respeta el valor de
    ``.env`` a través de ``Settings.run_migrations``.
    """

    value = os.getenv("MAILBRAIN_RUN_MIGRATIONS")
    if value is not None:
        return value.strip().lower() not in _DISABLED
    return get_settings().run_migrations


def _config() -> Config:
    config = Config(str(_ALEMBIC_INI))
    # alembic.ini usa una ruta relativa al cwd; la resolvemos desde el paquete.
    config.set_main_option("script_location", str(_SCRIPTS_DIR))
    return config


def apply_startup_migrations(engine: Engine, *, url: str) -> None:
    """Aplica o sella la revisión de Alembic según el estado de la base."""

    if is_memory_sqlite(url) or not migrations_enabled():
        return

    expected = set(Base.metadata.tables)
    with engine.connect() as connection:
        existing = set(inspect(connection).get_table_names())
        config = _config()
        config.attributes["connection"] = connection

        if "alembic_version" in existing:
            command.upgrade(config, "head")
            connection.commit()
            return

        missing = expected - existing
        if not missing:
            command.stamp(config, "head")
            connection.commit()
            return
        if missing == expected:
            command.upgrade(config, "head")
            connection.commit()
            return

        names = ", ".join(sorted(missing))
        raise RuntimeError(
            "Esquema parcial sin alembic_version; no se puede migrar con seguridad. "
            f"Tablas ausentes: {names}."
        )


__all__ = ["apply_startup_migrations", "migrations_enabled"]
