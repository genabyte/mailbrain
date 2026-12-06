"""Lectura del contador de cuota persistido.

La escritura atómica del ledger se implementó en la Fase 6; este repositorio
expone además el estado cacheado para que la capa de servicios no reescriba
sus contratos.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.db.models import QuotaUsage
from app.domain.quota import QuotaSnapshot


class UsageRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def snapshot(self) -> QuotaSnapshot | None:
        period = date.today().strftime("%Y-%m")
        with self._sessions() as session:
            row = session.get(QuotaUsage, period)
            if row is None:
                return None
            return QuotaSnapshot(used=row.used, limit=row.limit_snapshot, period=period)


__all__ = ["UsageRepository"]
