"""Adaptador FTS5 con detección en tiempo de ejecución y fallback ``LIKE``.

Aquí (y solo aquí, junto con ``db/base.py``) se permite SQL específico de
SQLite. Si la build no incluye FTS5, no se crea la tabla virtual y la
búsqueda cae automáticamente a ``LIKE``.
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import is_sqlite

_FTS_TABLE = "messages_fts"
_TRIGGERS = ("messages_fts_ai", "messages_fts_ad", "messages_fts_au")


def fts_available(engine: Engine) -> bool:
    """Comprueba de verdad que FTS5 se puede usar en esta build de SQLite."""

    if not is_sqlite(engine.url):
        return False
    try:
        with engine.connect() as connection:
            connection.execute(text("CREATE VIRTUAL TABLE temp.mailbrain_fts_probe USING fts5(probe)"))
            connection.execute(text("DROP TABLE temp.mailbrain_fts_probe"))
            connection.commit()
    except SQLAlchemyError:
        return False
    return True


def configure_fts(engine: Engine) -> str:
    """Crea la tabla FTS5 y sus triggers. Devuelve ``fts5`` o ``like``."""

    if not fts_available(engine):
        return "like"

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5("
                "subject, sender_name, sender_email, body_text, "
                "content='messages', content_rowid='rowid'"
                ")"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN "
                "INSERT INTO messages_fts(rowid, subject, sender_name, sender_email, body_text) "
                "VALUES (new.rowid, new.subject, new.sender_name, new.sender_email, new.body_text); "
                "END"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN "
                "INSERT INTO messages_fts(messages_fts, rowid, subject, sender_name, "
                "sender_email, body_text) "
                "VALUES ('delete', old.rowid, old.subject, old.sender_name, "
                "old.sender_email, old.body_text); "
                "END"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE ON messages BEGIN "
                "INSERT INTO messages_fts(messages_fts, rowid, subject, sender_name, "
                "sender_email, body_text) "
                "VALUES ('delete', old.rowid, old.subject, old.sender_name, "
                "old.sender_email, old.body_text); "
                "INSERT INTO messages_fts(rowid, subject, sender_name, sender_email, body_text) "
                "VALUES (new.rowid, new.subject, new.sender_name, new.sender_email, new.body_text); "
                "END"
            )
        )
    return "fts5"


def drop_fts(engine: Engine) -> None:
    """Elimina triggers y tabla virtual. Seguro si no existe o no hay FTS5."""

    with engine.begin() as connection:
        for trigger in _TRIGGERS:
            connection.execute(text(f"DROP TRIGGER IF EXISTS {trigger}"))
        connection.execute(text(f"DROP TABLE IF EXISTS {_FTS_TABLE}"))


def fts_match_expression(query: str) -> str:
    """Convierte texto libre en una expresión MATCH segura (sin operadores)."""

    tokens = re.findall(r"\w+", query, flags=re.UNICODE)
    return " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)


__all__ = [
    "configure_fts",
    "drop_fts",
    "fts_available",
    "fts_match_expression",
]
