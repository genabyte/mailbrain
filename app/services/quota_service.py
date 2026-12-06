"""Ledger de cuota mensual en SQLite: consumo atómico e idempotente.

Un análisis válido consume exactamente una unidad, sea local o cloud. El
análisis, su evento de cuota y el contador se escriben en una sola transacción
``BEGIN IMMEDIATE``: con varios hilos o procesos solo uno puede incrementar el
contador y el límite nunca se supera. Los fallos de proveedor no llegan a este
método, por lo que no consumen.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import date, datetime, time
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import MessageAnalysis, QuotaEvent, QuotaUsage, utcnow
from app.domain.quota import QuotaExceeded, QuotaGate, QuotaSnapshot
from app.repositories.analysis_repo import AnalysisRepository, result_from_row
from app.repositories.settings_repo import SettingsRepository
from app.schemas.ai import AnalysisResult


class QuotaService(QuotaGate):
    """Implementación persistente de :class:`QuotaGate` para la Fase 6."""

    def __init__(
        self,
        *,
        sessions: sessionmaker[Session],
        engine: Engine,
        settings: Settings,
        settings_repo: SettingsRepository,
        analyses: AnalysisRepository,
        period_for: Callable[[], str] | None = None,
    ) -> None:
        self._sessions = sessions
        self._engine = engine
        self._settings = settings
        self._settings_repo = settings_repo
        self._analyses = analyses
        self._period_for = period_for or (lambda: date.today().strftime("%Y-%m"))

    # ---------- configuración ----------

    def _period(self) -> str:
        return self._period_for()

    def _limit(self) -> int:
        # La variable de entorno tiene prioridad sobre app_settings (decisión 10).
        if os.getenv("MAILBRAIN_MONTHLY_QUOTA") is not None:
            return max(int(self._settings.monthly_quota), 0)
        return max(
            self._settings_repo.get_int("monthly_quota", self._settings.monthly_quota), 0
        )

    @staticmethod
    def _seed_used(session: Session, limit: int, mocked_used: int) -> int:
        """Siembra el estado de demo solo en una instalación completamente nueva."""

        existing = session.scalar(select(QuotaUsage).limit(1))
        if existing is not None:
            return 0
        return min(max(mocked_used, 0), limit)

    @staticmethod
    def _next_reset(period: str) -> datetime | None:
        try:
            year, month = (int(part) for part in period.split("-"))
            following = date(year + (month == 12), month % 12 + 1, 1)
        except (ValueError, AttributeError):
            return None
        return datetime.combine(following, time.min)

    def _mocked_used(self) -> int:
        return self._settings_repo.get_int("mocked_quota_used", self._settings.mocked_quota_used)

    # ---------- lecturas ----------

    def snapshot(self) -> QuotaSnapshot:
        period = self._period()
        limit = self._limit()
        mocked_used = self._mocked_used()
        with self._sessions() as session:
            row = session.get(QuotaUsage, period)
            used = row.used if row is not None else self._seed_used(session, limit, mocked_used)
        return QuotaSnapshot(used=max(used, 0), limit=limit, period=period)

    def can_analyze(self, request_id: str | None = None) -> bool:
        if request_id and self.find_event(request_id) is not None:
            return True
        return not self.snapshot().exhausted

    def find_event(self, request_id: str | None) -> QuotaEvent | None:
        if not request_id:
            return None
        period = self._period()
        with self._sessions() as session:
            return session.scalar(
                select(QuotaEvent).where(
                    QuotaEvent.period == period,
                    QuotaEvent.request_id == request_id,
                )
            )

    def existing_result(self, request_id: str | None) -> AnalysisResult | None:
        """Devuelve el análisis de un clic repetido, sin volver a consumir."""

        event = self.find_event(request_id)
        if event is None or not event.analysis_id:
            return None
        with self._sessions() as session:
            return result_from_row(session.get(MessageAnalysis, event.analysis_id))

    # ---------- escritura atómica ----------

    def consume(self, request_id: str | None = None) -> QuotaSnapshot:
        """Consume una unidad sin análisis (contrato ``QuotaGate``)."""

        period = self._period()
        limit = self._limit()
        mocked_used = self._mocked_used()
        with self._write_connection() as conn:
            try:
                with Session(bind=conn, autobegin=False, expire_on_commit=False) as session:
                    session.begin()
                    if self._find_event_in(session, period, request_id) is not None:
                        snapshot = self._snapshot_in(session, period, limit, mocked_used)
                    else:
                        usage = self._usage_in(session, period, limit, mocked_used)
                        self._assert_available(usage, limit)
                        event_id = f"QE-{uuid4().hex[:16]}"
                        session.add(
                            QuotaEvent(
                                id=event_id,
                                period=period,
                                request_id=request_id or event_id,
                                message_id=None,
                                analysis_id=None,
                                provider_id="manual",
                                created_at=utcnow(),
                            )
                        )
                        snapshot = self._increment(session, usage, limit)
                self._commit(conn)
            except Exception:
                self._rollback(conn)
                raise
        return snapshot

    def commit_analysis(
        self, message_id: str, result: AnalysisResult, request_id: str | None = None
    ) -> QuotaSnapshot:
        """Guarda análisis + evento + consumo en una única transacción."""

        period = self._period()
        limit = self._limit()
        mocked_used = self._mocked_used()
        with self._write_connection() as conn:
            try:
                with Session(bind=conn, autobegin=False, expire_on_commit=False) as session:
                    session.begin()
                    if self._find_event_in(session, period, request_id) is not None:
                        snapshot = self._snapshot_in(session, period, limit, mocked_used)
                    else:
                        usage = self._usage_in(session, period, limit, mocked_used)
                        self._assert_available(usage, limit)
                        analysis_id = self._analyses.save(message_id, result, session=session)
                        event_id = f"QE-{uuid4().hex[:16]}"
                        session.add(
                            QuotaEvent(
                                id=event_id,
                                period=period,
                                request_id=request_id or event_id,
                                message_id=message_id,
                                analysis_id=analysis_id,
                                provider_id=result.provider.value,
                                created_at=utcnow(),
                            )
                        )
                        snapshot = self._increment(session, usage, limit)
                self._commit(conn)
            except Exception:
                self._rollback(conn)
                raise
        return snapshot

    # ---------- helpers de transacción ----------

    def _write_connection(self) -> Connection:
        connection = self._engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        return connection

    @staticmethod
    def _commit(conn: Connection) -> None:
        conn.exec_driver_sql("COMMIT")

    @staticmethod
    def _rollback(conn: Connection) -> None:
        conn.exec_driver_sql("ROLLBACK")

    @staticmethod
    def _find_event_in(
        session: Session, period: str, request_id: str | None
    ) -> QuotaEvent | None:
        if not request_id:
            return None
        return session.scalar(
            select(QuotaEvent).where(
                QuotaEvent.period == period,
                QuotaEvent.request_id == request_id,
            )
        )

    def _usage_in(self, session: Session, period: str, limit: int, mocked_used: int) -> QuotaUsage:
        usage = session.get(QuotaUsage, period)
        if usage is None:
            usage = QuotaUsage(
                period=period,
                used=self._seed_used(session, limit, mocked_used),
                limit_snapshot=limit,
                reset_at=self._next_reset(period),
                updated_at=utcnow(),
            )
            session.add(usage)
            session.flush()
        return usage

    def _snapshot_in(
        self, session: Session, period: str, limit: int, mocked_used: int
    ) -> QuotaSnapshot:
        usage = session.get(QuotaUsage, period)
        used = usage.used if usage is not None else self._seed_used(session, limit, mocked_used)
        return QuotaSnapshot(used=max(used, 0), limit=limit, period=period)

    @staticmethod
    def _assert_available(usage: QuotaUsage, limit: int) -> None:
        if usage.used >= limit:
            raise QuotaExceeded("No quedan análisis disponibles en el periodo actual")

    @staticmethod
    def _increment(session: Session, usage: QuotaUsage, limit: int) -> QuotaSnapshot:
        usage.used += 1
        usage.limit_snapshot = limit
        usage.updated_at = utcnow()
        session.flush()
        return QuotaSnapshot(used=usage.used, limit=limit, period=usage.period)


__all__ = ["QuotaService"]
