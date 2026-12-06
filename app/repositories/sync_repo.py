"""Repositorio de ejecuciones de sincronización y sus checkpoints."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import SyncRun as SyncRunRow
from app.db.models import utcnow
from app.domain.enums import SyncStatus
from app.schemas.mail import SyncRunView


class SyncRunRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create(self, account_id: str, folder: str, cursor_before: str) -> SyncRunView:
        with self._sessions() as session:
            row = SyncRunRow(
                id=f"SYNC-{uuid4().hex[:16]}",
                account_id=account_id,
                folder=folder,
                status=SyncStatus.RUNNING.value,
                cursor_before=cursor_before,
                cursor_after=cursor_before,
                processed=0,
                inserted=0,
                duplicates=0,
                started_at=utcnow(),
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return self._view(row)

    def get(self, run_id: str) -> SyncRunView | None:
        with self._sessions() as session:
            row = session.get(SyncRunRow, run_id)
            return self._view(row) if row is not None else None

    def latest(self, account_id: str) -> SyncRunView | None:
        with self._sessions() as session:
            row = session.scalar(
                select(SyncRunRow)
                .where(SyncRunRow.account_id == account_id)
                .order_by(SyncRunRow.started_at.desc())
                .limit(1)
            )
            return self._view(row) if row is not None else None

    def resumable(self, account_id: str) -> SyncRunView | None:
        statuses = (
            SyncStatus.RUNNING.value,
            SyncStatus.PAUSED.value,
            SyncStatus.INTERRUPTED.value,
        )
        with self._sessions() as session:
            row = session.scalar(
                select(SyncRunRow)
                .where(SyncRunRow.account_id == account_id)
                .where(SyncRunRow.status.in_(statuses))
                .order_by(SyncRunRow.started_at.desc())
                .limit(1)
            )
            return self._view(row) if row is not None else None

    def interrupt_stale(self, older_than: datetime) -> list[SyncRunView]:
        """Marca los RUNNING sin finish y antiguos como INTERRUPTED.

        No hay columna de latido: se usa ``started_at`` y una antigüedad
        configurable. PAUSED no se toca porque es una pausa explícita.
        """

        with self._sessions() as session:
            rows = list(
                session.scalars(
                    select(SyncRunRow)
                    .where(SyncRunRow.status == SyncStatus.RUNNING.value)
                    .where(SyncRunRow.finished_at.is_(None))
                    .where(SyncRunRow.started_at < older_than)
                )
            )
            for row in rows:
                row.status = SyncStatus.INTERRUPTED.value
                row.error_code = "RESTART"
            if rows:
                session.commit()
            return [self._view(row) for row in rows]

    def update(
        self,
        run_id: str,
        *,
        status: SyncStatus | None = None,
        cursor_after: str | None = None,
        processed: int | None = None,
        inserted: int | None = None,
        duplicates: int | None = None,
        error_code: str | None = None,
        finished: bool = False,
    ) -> SyncRunView | None:
        with self._sessions() as session:
            row = session.get(SyncRunRow, run_id)
            if row is None:
                return None
            if status is not None:
                row.status = status.value
            if cursor_after is not None:
                row.cursor_after = cursor_after
            if processed is not None:
                row.processed = processed
            if inserted is not None:
                row.inserted = inserted
            if duplicates is not None:
                row.duplicates = duplicates
            if error_code is not None:
                row.error_code = error_code
            if finished:
                row.finished_at = utcnow()
            session.commit()
            session.refresh(row)
            return self._view(row)

    @staticmethod
    def _view(row: SyncRunRow) -> SyncRunView:
        try:
            status = SyncStatus(row.status)
        except ValueError:
            status = SyncStatus.FAILED
        return SyncRunView(
            id=row.id,
            account_id=row.account_id,
            folder=row.folder,
            status=status,
            cursor_after=row.cursor_after or "",
            processed=row.processed,
            inserted=row.inserted,
            duplicates=row.duplicates,
            started_at=row.started_at,
            finished_at=row.finished_at,
            error_code=row.error_code,
        )


__all__ = ["SyncRunRepository"]
