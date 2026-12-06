"""Repositorio de secretos de proveedores cloud.

La variable de entorno tiene prioridad y **nunca** se copia a la base de datos.
En BD solo se guarda el token cifrado y una pista de 4 caracteres.
"""

from __future__ import annotations

import os

from sqlalchemy.orm import Session, sessionmaker

from app.db.models import ProviderSecret as ProviderSecretRow
from app.db.models import utcnow
from app.security.crypto import decrypt, encrypt, mask_secret

ENV_OPENAI_KEY = "MAILBRAIN_OPENAI_API_KEY"


class ProviderSecretRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    @staticmethod
    def env_key(provider_id: str) -> str | None:
        if provider_id != "openai":
            return None
        value = os.environ.get(ENV_OPENAI_KEY, "").strip()
        return value or None

    def db_key(self, provider_id: str) -> str | None:
        with self._sessions() as session:
            row = session.get(ProviderSecretRow, provider_id)
            if row is None:
                return None
            try:
                return decrypt(row.api_key_enc)
            except Exception:
                return None

    def set(self, provider_id: str, secret: str) -> None:
        encrypted = encrypt(secret)
        hint = secret[-4:]
        with self._sessions() as session:
            row = session.get(ProviderSecretRow, provider_id)
            if row is None:
                row = ProviderSecretRow(provider_id=provider_id)
                session.add(row)
            row.api_key_enc = encrypted
            row.key_hint = hint
            row.updated_at = utcnow()
            session.commit()

    def delete(self, provider_id: str) -> None:
        with self._sessions() as session:
            row = session.get(ProviderSecretRow, provider_id)
            if row is not None:
                session.delete(row)
                session.commit()

    def source(self, provider_id: str) -> str:
        if self.env_key(provider_id):
            return "env"
        if self.db_key(provider_id):
            return "db"
        return "none"

    def effective_key(self, provider_id: str) -> str | None:
        return self.env_key(provider_id) or self.db_key(provider_id)

    def masked(self, provider_id: str) -> str:
        key = self.effective_key(provider_id)
        return mask_secret(key)

    def has_db_key(self, provider_id: str) -> bool:
        with self._sessions() as session:
            return session.get(ProviderSecretRow, provider_id) is not None


__all__ = ["ENV_OPENAI_KEY", "ProviderSecretRepository"]
