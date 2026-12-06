"""Búsqueda de correos: FTS5 cuando está disponible, ``LIKE`` en caso contrario."""

from __future__ import annotations

from sqlalchemy import bindparam, or_, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.base import is_sqlite
from app.db.fts import fts_available, fts_match_expression
from app.db.models import Message


class MessageSearch:
    def __init__(self, engine: Engine, *, mode: str | None = None) -> None:
        if mode is None:
            mode = "fts5" if fts_available(engine) else "like"
        if mode not in {"fts5", "like"}:
            raise ValueError(f"modo de búsqueda desconocido: {mode}")
        self._mode = mode
        self._sqlite = is_sqlite(engine.url)

    @property
    def mode(self) -> str:
        return self._mode

    def matching_ids(self, session: Session, query: str) -> list[str] | None:
        """Devuelve IDs coincidentes, ``None`` si no hay búsqueda que aplicar."""

        cleaned = query.strip()
        if not cleaned:
            return None
        if self._mode == "fts5" and self._sqlite:
            return self._fts_ids(session, cleaned)
        return self._like_ids(session, cleaned)

    @staticmethod
    def _like_ids(session: Session, query: str) -> list[str]:
        term = f"%{query}%"
        stmt = select(Message.id).where(
            or_(
                Message.subject.ilike(term),
                Message.sender_name.ilike(term),
                Message.sender_email.ilike(term),
                Message.body_text.ilike(term),
            )
        )
        return list(session.scalars(stmt))

    @staticmethod
    def _fts_ids(session: Session, query: str) -> list[str]:
        expression = fts_match_expression(query)
        if not expression:
            return []
        rows = list(
            session.execute(
                text("SELECT rowid FROM messages_fts WHERE messages_fts MATCH :query"),
                {"query": expression},
            ).scalars()
        )
        if not rows:
            return []
        stmt = text("SELECT id FROM messages WHERE rowid IN :rowids").bindparams(
            bindparam("rowids", expanding=True)
        )
        return list(session.execute(stmt, {"rowids": rows}).scalars())


__all__ = ["MessageSearch"]
