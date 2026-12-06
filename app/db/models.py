"""Modelos SQLAlchemy del esquema completo descrito en la propuesta.

Los identificadores de correo son cadenas para conservar las URLs de la
demo (``MSG-1042``) y permitir IDs de proveedores externos en el futuro.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    """Marca de tiempo naive en UTC (compatible con SQLite y PostgreSQL)."""

    return datetime.now(UTC).replace(tzinfo=None)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class MailAccount(Base):
    __tablename__ = "mail_accounts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    type: Mapped[str] = mapped_column(String(16), default="imap")
    display_name: Mapped[str] = mapped_column(String(120))
    email_address: Mapped[str | None] = mapped_column(String(255))
    host: Mapped[str | None] = mapped_column(String(255))
    port: Mapped[int | None] = mapped_column(Integer)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=True)
    auth_method: Mapped[str] = mapped_column(String(16), default="password")
    username: Mapped[str | None] = mapped_column(String(255))
    secret_enc: Mapped[str | None] = mapped_column(Text)
    folder: Mapped[str] = mapped_column(String(120), default="INBOX")
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(24), default="disconnected")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("mail_accounts.id", ondelete="CASCADE"), index=True
    )
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    scopes_json: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    tenant_id: Mapped[str | None] = mapped_column(String(64), index=True)
    token_cache_enc: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ProviderSecret(Base):
    __tablename__ = "provider_secrets"

    provider_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    api_key_enc: Mapped[str] = mapped_column(Text)
    key_hint: Mapped[str] = mapped_column(String(4), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ConsentEvent(Base):
    __tablename__ = "consent_events"
    __table_args__ = (
        Index("ix_consent_events_provider_granted", "provider_id", "granted_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(40), index=True)
    consent_version: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(16))
    granted_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    ui_locale: Mapped[str] = mapped_column(String(10), default="es")


class SyncRun(Base):
    __tablename__ = "sync_runs"
    __table_args__ = (Index("ix_sync_runs_account_started", "account_id", "started_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("mail_accounts.id", ondelete="CASCADE"), index=True
    )
    folder: Mapped[str] = mapped_column(String(120), default="INBOX")
    status: Mapped[str] = mapped_column(String(24), default="pending")
    cursor_before: Mapped[str | None] = mapped_column(Text)
    cursor_after: Mapped[str | None] = mapped_column(Text)
    processed: Mapped[int] = mapped_column(Integer, default=0)
    inserted: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    error_code: Mapped[str | None] = mapped_column(String(40))


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    color: Mapped[str] = mapped_column(String(16), default="#64748b")
    is_default: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "folder", "provider_message_id", name="uq_messages_dedup"
        ),
        Index("ix_messages_account_sent", "account_id", "sent_at"),
        Index("ix_messages_category", "category_id"),
        Index("ix_messages_priority", "priority"),
        Index("ix_messages_analysis_status", "analysis_status"),
        Index("ix_messages_current_analysis", "current_analysis_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("mail_accounts.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(24), default="demo")
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    folder: Mapped[str] = mapped_column(String(120), default="INBOX")
    message_id_header: Mapped[str | None] = mapped_column(String(255))
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    sender_name: Mapped[str] = mapped_column(String(200))
    sender_email: Mapped[str] = mapped_column(String(255))
    recipients_json: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    subject: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    body_text: Mapped[str] = mapped_column(Text, default="")
    body_html: Mapped[str | None] = mapped_column(Text)
    body_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    has_attachments: Mapped[bool] = mapped_column(Boolean, default=False)
    attachment_count: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sync_run_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sync_runs.id", ondelete="SET NULL")
    )
    synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    # No es FK física: SQLite no permite añadir FKs circulares con ALTER TABLE.
    # La integridad se mantiene en la capa de repositorios.
    current_analysis_id: Mapped[str | None] = mapped_column(String(64))
    analysis_status: Mapped[str] = mapped_column(String(24), default="pending")
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    priority: Mapped[str] = mapped_column(String(16), default="media")
    is_cloud: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    category: Mapped[Category] = relationship(lazy="joined")
    current_analysis: Mapped[MessageAnalysis | None] = relationship(
        "MessageAnalysis",
        primaryjoin="Message.current_analysis_id == MessageAnalysis.id",
        foreign_keys="Message.current_analysis_id",
        uselist=False,
        viewonly=True,
        lazy="selectin",
    )


class MessageAnalysis(Base):
    __tablename__ = "message_analyses"
    __table_args__ = (Index("ix_message_analyses_message_created", "message_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="analyzed")
    provider_id: Mapped[str] = mapped_column(String(40), index=True)
    is_cloud: Mapped[bool] = mapped_column(Boolean, default=False)
    model_name: Mapped[str | None] = mapped_column(String(80))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))
    category_raw: Mapped[str | None] = mapped_column(String(80))
    priority: Mapped[str | None] = mapped_column(String(16))
    extracted_json: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict)
    actions_json: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    external_usage_json: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(40))
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    category: Mapped[Category | None] = relationship(lazy="joined")


class QuotaEvent(Base):
    __tablename__ = "quota_events"
    __table_args__ = (
        UniqueConstraint("period", "request_id", name="uq_quota_events_period_request"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    period: Mapped[str] = mapped_column(String(7), index=True)
    request_id: Mapped[str] = mapped_column(String(120))
    message_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("messages.id", ondelete="SET NULL")
    )
    analysis_id: Mapped[str | None] = mapped_column(String(64))
    provider_id: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class QuotaUsage(Base):
    __tablename__ = "quota_usage"

    period: Mapped[str] = mapped_column(String(7), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, default=0)
    limit_snapshot: Mapped[int] = mapped_column(Integer, default=0)
    reset_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ActivityEvent(Base):
    __tablename__ = "activity_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="system")
    entity_id: Mapped[str | None] = mapped_column(String(64))
    # Texto genérico o clave i18n: nunca contenido de correo ni secretos.
    message: Mapped[str] = mapped_column(String(255))
    level: Mapped[str] = mapped_column(String(16), default="info")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    storage_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


__all__ = [
    "ActivityEvent",
    "AppSetting",
    "Attachment",
    "Category",
    "ConsentEvent",
    "MailAccount",
    "Message",
    "MessageAnalysis",
    "OAuthToken",
    "ProviderSecret",
    "QuotaEvent",
    "QuotaUsage",
    "SyncRun",
    "utcnow",
]
