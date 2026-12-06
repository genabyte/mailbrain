"""Vistas seguras de correo para plantillas y respuestas HTMX."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.domain.enums import MailAuthMethod, SyncStatus


@dataclass(frozen=True)
class MailAccountView:
    """Nunca expone ``secret_enc`` ni la contraseña en claro."""

    id: str
    display_name: str
    email_address: str
    host: str
    port: int
    use_ssl: bool
    auth_method: MailAuthMethod
    username: str
    folder: str
    sync_enabled: bool
    status: str
    last_sync_at: datetime | None
    secret_masked: str
    has_secret: bool

    @property
    def auth_label_key(self) -> str:
        return f"settings.mail.auth.{self.auth_method.value}"


@dataclass(frozen=True)
class SyncRunView:
    id: str
    account_id: str
    folder: str
    status: SyncStatus
    cursor_after: str
    processed: int
    inserted: int
    duplicates: int
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None

    @property
    def status_label_key(self) -> str:
        return f"settings.mail.sync.status.{self.status.value}"


@dataclass(frozen=True)
class GraphAccountView:
    """ Vista segura de la cuenta Graph: nunca expone tokens ni caché MSAL. """

    account_id: str
    email_address: str
    display_name: str
    tenant_id: str
    scopes: tuple[str, ...]
    expires_at: datetime | None
    status: str
    has_refresh_token: bool
    has_token_cache: bool

    @property
    def connected(self) -> bool:
        return self.status == "connected"

    @property
    def needs_reconnect(self) -> bool:
        return self.status == "reconnect_required"


__all__ = ["GraphAccountView", "MailAccountView", "SyncRunView"]
