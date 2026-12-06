"""Repositorio de ``app_settings``."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import AppSetting, utcnow


class SettingsRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, key: str, default: Any = None) -> Any:
        with self._sessions() as session:
            row = session.get(AppSetting, key)
            if row is None:
                return default
            return row.value_json

    def get_int(self, key: str, default: int) -> int:
        value = self.get(key, default)
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def set(self, key: str, value: Any) -> None:
        with self._sessions() as session:
            row = session.get(AppSetting, key)
            if row is None:
                row = AppSetting(key=key, value_json=value)
                session.add(row)
            else:
                row.value_json = value
                row.updated_at = utcnow()
            session.commit()

    def all(self) -> dict[str, Any]:
        with self._sessions() as session:
            return {row.key: row.value_json for row in session.scalars(select(AppSetting))}


__all__ = ["SettingsRepository"]
