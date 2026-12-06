"""Fase 7: arranque seguro, criterio de Alembic y recuperación de runs."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import init_db
from app.db.models import SyncRun as SyncRunRow
from app.db.models import utcnow
from app.domain.enums import SyncStatus
from app.repositories.account_repo import DEMO_ACCOUNT_ID
from app.repositories.sync_repo import SyncRunRepository
from app.web import deps

HEAD = "41c77584322e"


def _tables(engine: Any) -> set[str]:
    with engine.connect() as connection:
        return set(inspect(connection).get_table_names())


def _version(engine: Any) -> str | None:
    with engine.connect() as connection:
        row = connection.exec_driver_sql("SELECT version_num FROM alembic_version").fetchone()
    return str(row[0]) if row else None


def _reset(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("MAILBRAIN_DATABASE_URL", url)
    monkeypatch.delenv("MAILBRAIN_RUN_MIGRATIONS", raising=False)
    deps.reset_demo_state()


def test_memory_database_keeps_using_create_all(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset(monkeypatch, "sqlite:///:memory:")
    try:
        deps.prepare_database()
        tables = _tables(deps.demo_engine())
        assert "quota_usage" in tables
        assert "alembic_version" not in tables
    finally:
        deps.reset_demo_state()


def test_fresh_file_database_is_upgraded_to_head(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    _reset(monkeypatch, url)
    try:
        deps.prepare_database()
        assert "alembic_version" in _tables(deps.demo_engine())
        assert _version(deps.demo_engine()) == HEAD
    finally:
        deps.reset_demo_state()


def test_legacy_database_is_stamped_without_recreating_tables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    _reset(monkeypatch, url)
    try:
        init_db(deps.demo_engine())
        assert "alembic_version" not in _tables(deps.demo_engine())
        deps.prepare_database()
        assert _version(deps.demo_engine()) == HEAD
        assert "quota_events" in _tables(deps.demo_engine())
    finally:
        deps.reset_demo_state()


def test_partial_database_fails_loudly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    url = f"sqlite:///{tmp_path / 'partial.db'}"
    _reset(monkeypatch, url)
    try:
        engine = deps.demo_engine()
        init_db(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE quota_events")
        with pytest.raises(RuntimeError, match="Esquema parcial"):
            deps.prepare_database()
    finally:
        deps.reset_demo_state()


def test_migrations_can_be_disabled_explicitly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    url = f"sqlite:///{tmp_path / 'no-migrations.db'}"
    _reset(monkeypatch, url)
    monkeypatch.setenv("MAILBRAIN_RUN_MIGRATIONS", "0")
    try:
        deps.prepare_database()
        assert "quota_usage" in _tables(deps.demo_engine())
        assert "alembic_version" not in _tables(deps.demo_engine())
    finally:
        deps.reset_demo_state()


def test_stale_running_sync_is_interrupted_on_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    url = f"sqlite:///{tmp_path / 'sync.db'}"
    _reset(monkeypatch, url)
    try:
        deps.prepare_database()
        sessions: sessionmaker[Session] = deps.demo_session_factory()
        old = utcnow() - timedelta(hours=2)
        with sessions() as session:
            session.add_all(
                [
                    SyncRunRow(
                        id="SYNC-OLD",
                        account_id=DEMO_ACCOUNT_ID,
                        folder="INBOX",
                        status=SyncStatus.RUNNING.value,
                        cursor_before="",
                        cursor_after="",
                        started_at=old,
                    ),
                    SyncRunRow(
                        id="SYNC-FRESH",
                        account_id=DEMO_ACCOUNT_ID,
                        folder="INBOX",
                        status=SyncStatus.RUNNING.value,
                        cursor_before="",
                        cursor_after="",
                        started_at=utcnow(),
                    ),
                    SyncRunRow(
                        id="SYNC-PAUSED",
                        account_id=DEMO_ACCOUNT_ID,
                        folder="INBOX",
                        status=SyncStatus.PAUSED.value,
                        cursor_before="",
                        cursor_after="",
                        started_at=old,
                    ),
                ]
            )
            session.commit()

        recovered = deps.recover_sync_runs()
        assert [run.id for run in recovered] == ["SYNC-OLD"]

        runs = SyncRunRepository(sessions)
        old_run = runs.get("SYNC-OLD")
        assert old_run is not None
        assert old_run.status is SyncStatus.INTERRUPTED
        assert old_run.error_code == "RESTART"
        assert runs.get("SYNC-FRESH").status is SyncStatus.RUNNING  # type: ignore[union-attr]
        assert runs.get("SYNC-PAUSED").status is SyncStatus.PAUSED  # type: ignore[union-attr]
    finally:
        deps.reset_demo_state()
