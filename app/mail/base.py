"""Contratos y tipos compartidos de los proveedores de correo.

Ningún tipo contiene secretos en campos serializados: ``MailAccountConfig.secret``
se usa solo en memoria durante la conexión y nunca se incluye en vistas, logs
ni respuestas HTMX.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol

from app.domain.enums import MailAuthMethod


@dataclass(frozen=True)
class MailAccountConfig:
    """Configuración mínima para abrir una sesión de solo lectura."""

    id: str
    host: str
    port: int
    use_ssl: bool
    username: str
    secret: str | None
    folder: str = "INBOX"
    auth_method: MailAuthMethod = MailAuthMethod.PASSWORD


@dataclass(frozen=True)
class MailConnectionStatus:
    """Resultado normalizado de ``test_connection()`` (sin secretos)."""

    available: bool
    code: str
    latency_ms: int = 0
    folder: str | None = None


@dataclass(frozen=True)
class MessageMeta:
    """Metadatos previos al fetch del cuerpo, para aplicar límites."""

    uid: int
    size_bytes: int
    internal_date: datetime | None
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class MailboxSnapshot:
    """Estado del buzón seleccionado en readonly + metadatos del lote.

    ``delta_link`` y ``deleted_ids`` solo los usa Graph (Delta Query); IMAP
    devuelve los valores por omisión, por lo que su comportamiento no cambia.
    """

    uidvalidity: str
    exists: int
    messages: tuple[MessageMeta, ...]
    delta_link: str | None = None
    deleted_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class FetchedMessage:
    """Correo ya parseado, seguro para persistir y enviar al analizador."""

    uid: int
    provider_message_id: str
    message_id_header: str | None
    subject: str
    sender_name: str
    sender_email: str
    recipients: tuple[str, ...]
    sent_at: datetime
    received_at: datetime | None
    body_text: str
    body_truncated: bool
    has_attachments: bool
    attachment_count: int
    size_bytes: int
    content_hash: str


@dataclass(frozen=True)
class SyncCursor:
    """Checkpoint reanudable guardado en ``sync_runs.cursor_after``.

    IMAP guarda ``(uidvalidity, last_uid)``. Graph añade ``delta_link``, el
    ``@odata.deltaLink`` devuelto por Microsoft. El formato anterior sigue
    siendo válido y se decodiza sin cambios.
    """

    uidvalidity: str
    last_uid: int = 0
    delta_link: str | None = None

    def encode(self) -> str:
        payload: dict[str, object] = {
            "uidvalidity": self.uidvalidity,
            "last_uid": self.last_uid,
        }
        if self.delta_link:
            payload["delta_link"] = self.delta_link
        return json.dumps(payload)

    @classmethod
    def decode(cls, value: str | None) -> SyncCursor | None:
        if not value:
            return None
        try:
            payload = json.loads(value)
            link = payload.get("delta_link")
            return cls(
                uidvalidity=str(payload["uidvalidity"]),
                last_uid=max(int(payload.get("last_uid", 0)), 0),
                delta_link=str(link) if link else None,
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None


class InteractionRequired(Exception):
    """MSAL necesita intervención del usuario: no es un error fatal.

    Se define aquí para que servicios y rutas puedan manejarlo sin importar
    ``msal``. El wrapper de MSAL traduce su ``InteractionRequiredAuthError``
    a esta excepción antes de cruzar la capa de correo.
    """


class MailProvider(Protocol):
    """Puerto de correo. Implementaciones: IMAP (Fase 4) y Graph (Fase 5)."""

    provider_id: str
    display_name: str
    supported_auth_methods: tuple[MailAuthMethod, ...]

    def test_connection(self, config: MailAccountConfig) -> MailConnectionStatus: ...

    def list_folders(self, config: MailAccountConfig) -> tuple[str, ...]: ...

    def fetch_metadata(
        self,
        config: MailAccountConfig,
        *,
        since: date | None = None,
        limit: int = 25,
        max_size_bytes: int = 5_000_000,
        cursor: SyncCursor | None = None,
    ) -> MailboxSnapshot: ...

    def fetch_messages(
        self, config: MailAccountConfig, uids: Sequence[int]
    ) -> tuple[FetchedMessage, ...]: ...

    def close(self) -> None: ...


class GraphAuthClient(Protocol):
    """Operaciones MSAL aisladas de web y servicios (sin secretos en la API)."""

    def authorization_url(
        self, *, state: str, code_challenge: str, redirect_uri: str
    ) -> str: ...

    def redeem_code(
        self, *, code: str, state: str, code_verifier: str, redirect_uri: str
    ) -> dict[str, Any]: ...

    def acquire_silent(
        self, *, token_cache: dict[str, Any], scopes: tuple[str, ...], account_hint: str
    ) -> dict[str, Any] | None: ...


class GraphHttp(Protocol):
    """Cliente HTTP inyectable para Graph (permita dobles en pruebas)."""

    def get(
        self, url: str, *, headers: dict[str, str], params: dict[str, str] | None = None
    ) -> dict[str, Any]: ...


ClientFactory = Any  # imapclient.IMAPClient o un doble de prueba.


__all__ = [
    "ClientFactory",
    "FetchedMessage",
    "GraphAuthClient",
    "GraphHttp",
    "InteractionRequired",
    "MailAccountConfig",
    "MailConnectionStatus",
    "MailProvider",
    "MailboxSnapshot",
    "MessageMeta",
    "SyncCursor",
]
