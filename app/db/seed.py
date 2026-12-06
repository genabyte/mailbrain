"""Datos iniciales: ajustes, 11 categorías y correos ficticios de la demo.

La función es idempotente: puede ejecutarse en cada arranque sin duplicar
filas. Los correos siguen siendo inventados; no hay conexión a buzones.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.data.mock_data import ACTIVITY_EVENTS, ANALYSIS_FIXTURES, MOCK_MESSAGES
from app.db.models import (
    ActivityEvent,
    AppSetting,
    Category,
    MailAccount,
    Message,
    MessageAnalysis,
    utcnow,
)
from app.domain.enums import AnalysisStatus

CATEGORY_DEFAULTS: tuple[tuple[str, str, str], ...] = (
    ("comercial", "Comercial", "#38bdf8"),
    ("ventas", "Ventas", "#22d3ee"),
    ("pedido", "Pedido", "#818cf8"),
    ("factura", "Factura", "#f97316"),
    ("incidencia", "Incidencia", "#fb7185"),
    ("soporte-tecnico", "Soporte técnico", "#f472b6"),
    ("proveedor", "Proveedor", "#a78bfa"),
    ("recursos-humanos", "Recursos humanos", "#34d399"),
    ("informativo", "Informativo", "#60a5fa"),
    ("spam", "Spam", "#94a3b8"),
    ("otros", "Otros", "#64748b"),
)

DEMO_ACCOUNT_ID = "demo-local"


def default_settings(settings: Settings) -> dict[str, Any]:
    """Valores iniciales persistidos en ``app_settings``."""

    return {
        "ui.locale": settings.ui_locale,
        # Clave canónica según §7 de la propuesta; se conserva el prefijo en
        # el resto de claves para agrupar la configuración por dominio.
        "monthly_quota": settings.monthly_quota,
        "mocked_quota_used": settings.mocked_quota_used,
        # La demo arranca en modo simulado para funcionar sin Ollama ni red.
        # El Registry usa Ollama como proveedor local por defecto y la UI
        # permite activarlo sin tocar el código.
        "ai.provider": "mock",
        "ai.model": "qwen2.5:7b-instruct",
        "ai.cloud_model": "gpt-4o-mini",
        "ai.temperature": 0.1,
        "ai.timeout_s": settings.ollama_timeout_s,
        "consent.version": "2026-11-v1",
        "sync.min_interval_minutes": 15,
        "sync.batch_size": 25,
        "sync.stale_run_minutes": 30,
    }


def seed_database(
    session: Session,
    *,
    settings: Settings | None = None,
    include_demo_data: bool = True,
) -> None:
    """Inserta lo que falte. Seguro para arranques repetidos."""

    settings = settings or get_settings()
    _seed_settings(session, settings)
    _seed_categories(session)

    if include_demo_data:
        _seed_account(session)
        _seed_messages(session)
        _seed_activity(session)

    session.commit()


def _seed_settings(session: Session, settings: Settings) -> None:
    for key, value in default_settings(settings).items():
        if session.get(AppSetting, key) is None:
            session.add(AppSetting(key=key, value_json=value, updated_at=utcnow()))
    # Instalaciones de Fase 7 conservaban el antiguo valor 30 s. Solo se
    # actualiza ese valor heredado: un usuario que haya elegido otro timeout
    # mantiene su configuración.
    legacy = session.get(AppSetting, "ai.timeout_s")
    if legacy is not None and legacy.value_json == 30:
        legacy.value_json = settings.ollama_timeout_s
        legacy.updated_at = utcnow()


def _seed_categories(session: Session) -> None:
    existing = set(session.scalars(select(Category.slug)))
    for order, (slug, name, color) in enumerate(CATEGORY_DEFAULTS, start=1):
        if slug in existing:
            continue
        session.add(
            Category(
                slug=slug,
                name=name,
                color=color,
                is_default=True,
                sort_order=order,
            )
        )
    session.flush()


def _seed_account(session: Session) -> None:
    if session.get(MailAccount, DEMO_ACCOUNT_ID) is None:
        session.add(
            MailAccount(
                id=DEMO_ACCOUNT_ID,
                type="demo",
                display_name="Buzón de demostración",
                email_address="equipo@genabyte.com",
                folder="INBOX",
                sync_enabled=False,
                status="disconnected",
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        session.flush()


def _seed_messages(session: Session) -> None:
    slugs = {slug for slug, _name, _color in CATEGORY_DEFAULTS}
    category_ids = {
        slug: int(identifier)
        for slug, identifier in session.execute(
            select(Category.slug, Category.id).where(Category.slug.in_(slugs))
        )
    }

    for mock in MOCK_MESSAGES:
        if session.get(Message, mock.id) is not None:
            continue
        fixture = ANALYSIS_FIXTURES.get(mock.id)
        analysis_id: str | None = None
        status = AnalysisStatus.PENDING.value
        if fixture is not None:
            analysis_id = f"AN-{mock.id}"
            status = AnalysisStatus.ANALYZED.value
            if session.get(MessageAnalysis, analysis_id) is None:
                usage: dict[str, int] = {}
                if fixture.input_tokens is not None:
                    usage["input_tokens"] = fixture.input_tokens
                if fixture.output_tokens is not None:
                    usage["output_tokens"] = fixture.output_tokens
                session.add(
                    MessageAnalysis(
                        id=analysis_id,
                        message_id=mock.id,
                        status="analyzed",
                        provider_id=fixture.provider.value,
                        is_cloud=fixture.is_cloud,
                        model_name=fixture.model,
                        prompt_version=fixture.prompt_version,
                        summary=fixture.analysis.summary,
                        category_id=category_ids.get(fixture.analysis.category.value),
                        category_raw=fixture.analysis.category_raw,
                        priority=fixture.analysis.priority.value,
                        extracted_json=fixture.analysis.extracted.model_dump(mode="json"),
                        actions_json=[
                            item.model_dump(mode="json") for item in fixture.analysis.actions
                        ],
                        external_usage_json=usage,
                        duration_ms=fixture.duration_ms,
                        created_at=mock.sent_at,
                    )
                )
        elif mock.status is AnalysisStatus.ERROR:
            status = AnalysisStatus.ERROR.value

        session.add(
            Message(
                id=mock.id,
                account_id=DEMO_ACCOUNT_ID,
                provider="mock",
                provider_message_id=mock.id,
                folder="INBOX",
                message_id_header=f"<{mock.id}@genabyte.local>",
                sender_name=mock.sender_name,
                sender_email=mock.sender_email,
                recipients_json=list(mock.recipients),
                subject=mock.subject,
                sent_at=mock.sent_at,
                received_at=mock.sent_at,
                body_text=mock.body_text,
                body_truncated=False,
                has_attachments=False,
                attachment_count=0,
                size_bytes=len(mock.body_text.encode("utf-8")),
                synced_at=mock.sent_at,
                current_analysis_id=analysis_id,
                analysis_status=status,
                category_id=category_ids[mock.category.value],
                priority=mock.priority.value,
                is_cloud=mock.is_cloud,
                created_at=mock.sent_at,
                updated_at=mock.sent_at,
            )
        )
    session.flush()


def _seed_activity(session: Session) -> None:
    for event in ACTIVITY_EVENTS:
        if session.get(ActivityEvent, event.id) is None:
            session.add(
                ActivityEvent(
                    id=event.id,
                    event_type=event.kind,
                    entity_type="system",
                    entity_id=event.id,
                    message=event.title_key,
                    level=event.level,
                    created_at=event.created_at,
                )
            )
    session.flush()


__all__ = ["CATEGORY_DEFAULTS", "default_settings", "seed_database"]
