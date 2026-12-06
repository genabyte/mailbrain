"""Engine, sesiones y PRAGMAs de la base de datos local.

Toda la configuración específica de SQLite (PRAGMAs, pool en memoria) vive
aquí. El resto de la aplicación usa únicamente la API de SQLAlchemy.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import MetaData, create_engine, event, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=_NAMING_CONVENTION)


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_configured_url: str | None = None


def is_sqlite(url: str | URL) -> bool:
    """Devuelve ``True`` para URLs ``sqlite:`` (incluida la memoria)."""

    return make_url(url).get_backend_name() == "sqlite"


def is_memory_sqlite(url: str | URL) -> bool:
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        return False
    database = parsed.database or ""
    return database in ("", ":memory:") or "mode=memory" in database


def build_engine(url: str, *, echo: bool = False) -> Engine:
    """Crea un engine con las opciones adecuadas al backend."""

    if is_sqlite(url):
        kwargs: dict[str, Any] = {"echo": echo}
        if is_memory_sqlite(url):
            kwargs.update(
                poolclass=StaticPool,
                connect_args={"check_same_thread": False},
            )
        else:
            kwargs["connect_args"] = {"timeout": 5}
        engine = create_engine(url, **kwargs)

        memory = is_memory_sqlite(url)

        @event.listens_for(engine, "connect")
        def _apply_pragmas(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
                if not memory:
                    cursor.execute("PRAGMA journal_mode=WAL")
            finally:
                cursor.close()

        return engine
    return create_engine(url, echo=echo)


def configure_database(url: str, *, echo: bool = False) -> Engine:
    """Configura el engine global. Idempotente para la misma URL."""

    global _engine, _session_factory, _configured_url
    if _engine is not None and _configured_url == url:
        return _engine
    _engine = build_engine(url, echo=echo)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    _configured_url = url
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        from app.config import get_settings

        settings = get_settings()
        configure_database(settings.database_url, echo=settings.db_echo)
    assert _engine is not None
    return _engine


def session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


def SessionLocal() -> Session:  # noqa: N802 - nombre histórico de SQLAlchemy
    """Devuelve una sesión nueva; quien la usa debe cerrarla."""

    return session_factory()()


def get_session() -> Iterator[Session]:
    """Dependencia FastAPI: una sesión por petición."""

    with SessionLocal() as session:
        yield session


def init_db(engine: Engine | None = None) -> None:
    """Crea tablas e índices. Alembic es la vía oficial para migraciones."""

    from app.db import models  # noqa: F401 - registra los modelos en Base.metadata
    from app.db.fts import configure_fts

    target = engine or get_engine()
    Base.metadata.create_all(target)
    configure_fts(target)


def reset_database() -> None:
    """Utilities para pruebas: descarta engine y sesiones cacheados."""

    global _engine, _session_factory, _configured_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _configured_url = None


def database_status() -> dict[str, str | bool]:
    """Datos mínimos para preflight, sin exponer la URL completa."""

    engine = get_engine()
    return {
        "backend": engine.dialect.name,
        "memory": is_memory_sqlite(engine.url),
        "tables": "ready" if _engine is not None else "unknown",
    }


def table_names() -> list[str]:
    from app.db import models  # noqa: F401

    return sorted(Base.metadata.tables)


def table_count(engine: Engine | None = None) -> int:
    from sqlalchemy import inspect

    return len(inspect(engine or get_engine()).get_table_names())


def ping(engine: Engine | None = None) -> bool:
    target = engine or get_engine()
    with target.connect() as connection:
        connection.execute(text("SELECT 1"))
    return True


__all__ = [
    "Base",
    "SessionLocal",
    "build_engine",
    "configure_database",
    "database_status",
    "get_engine",
    "get_session",
    "init_db",
    "is_memory_sqlite",
    "is_sqlite",
    "ping",
    "reset_database",
    "session_factory",
    "table_count",
    "table_names",
]
