"""Base común de los repositorios SQLAlchemy.

Los repositorios reciben un ``sessionmaker`` y abren una sesión corta por
operación, de modo que pueden usarse tanto desde FastAPI como desde pruebas
sin acoplarse al ciclo de vida de una petición.
"""

from __future__ import annotations

from typing import TypeVar

from sqlalchemy.orm import Session, sessionmaker

T = TypeVar("T")


class SqlRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def _session(self) -> Session:
        return self._sessions()


__all__ = ["SqlRepository"]
