"""Consentimiento cloud versionado y revocable.

Cada decisión se registra en ``consent_events``. No se almacena contenido de
correo: solo proveedor, versión del texto, acción y marca de tiempo.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import ConsentEvent as ConsentRow
from app.db.models import utcnow

CONSENT_VERSION = "2026-11-v1"
CONSENT_TEXT = (
    "Autorizo el envío del contenido de los correos seleccionados a OpenAI para su análisis. "
    "Soy consciente de que el coste corre a cargo de mi propia API Key y de que puedo revocar "
    "este consentimiento en cualquier momento."
)
CLOUD_PROVIDERS = frozenset({"openai"})


@runtime_checkable
class ConsentGate(Protocol):
    """Contrato usado por el Registry antes de cualquier llamada cloud."""

    def is_granted(self, provider_id: str) -> bool: ...

    def grant(self, provider_id: str, *, ui_locale: str = "es") -> None: ...

    def revoke(self, provider_id: str) -> None: ...


class DatabaseConsentGate:
    """Implementación persistente basada en ``consent_events``."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    @property
    def version(self) -> str:
        return CONSENT_VERSION

    @property
    def text(self) -> str:
        return CONSENT_TEXT

    def is_granted(self, provider_id: str) -> bool:
        with self._sessions() as session:
            row = session.scalar(
                select(ConsentRow)
                .where(ConsentRow.provider_id == provider_id)
                .order_by(
                    func.coalesce(ConsentRow.revoked_at, ConsentRow.granted_at).desc(),
                    ConsentRow.id.desc(),
                )
                .limit(1)
            )
            return bool(
                row
                and row.action == "granted"
                and row.consent_version == CONSENT_VERSION
                and row.revoked_at is None
            )

    def grant(self, provider_id: str, *, ui_locale: str = "es") -> None:
        with self._sessions() as session:
            session.add(
                ConsentRow(
                    id=f"CON-{uuid4().hex[:16]}",
                    provider_id=provider_id,
                    consent_version=CONSENT_VERSION,
                    action="granted",
                    granted_at=utcnow(),
                    revoked_at=None,
                    ui_locale=ui_locale,
                )
            )
            session.commit()

    def revoke(self, provider_id: str) -> None:
        with self._sessions() as session:
            session.add(
                ConsentRow(
                    id=f"CON-{uuid4().hex[:16]}",
                    provider_id=provider_id,
                    consent_version=CONSENT_VERSION,
                    action="revoked",
                    granted_at=None,
                    revoked_at=utcnow(),
                    ui_locale="es",
                )
            )
            session.commit()

    def revoke_all_cloud(self) -> None:
        for provider_id in CLOUD_PROVIDERS:
            self.revoke(provider_id)


__all__ = [
    "CONSENT_TEXT",
    "CONSENT_VERSION",
    "CLOUD_PROVIDERS",
    "ConsentGate",
    "DatabaseConsentGate",
]
