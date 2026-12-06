"""Capa de correo: proveedores, parseo seguro y sincronización local."""

from __future__ import annotations

from app.mail.base import (
    FetchedMessage,
    MailAccountConfig,
    MailboxSnapshot,
    MailConnectionStatus,
    MailProvider,
    MessageMeta,
    SyncCursor,
)

__all__ = [
    "FetchedMessage",
    "MailAccountConfig",
    "MailConnectionStatus",
    "MailProvider",
    "MailboxSnapshot",
    "MessageMeta",
    "SyncCursor",
]
