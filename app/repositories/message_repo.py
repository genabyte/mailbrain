"""Repositorio SQL de mensajes, estadísticas, actividad y análisis."""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import ActivityEvent as ActivityRow
from app.db.models import Category as CategoryRow
from app.db.models import Message as MessageRow
from app.db.models import MessageAnalysis
from app.domain.enums import AIProviderKind, AnalysisStatus, Category, Priority
from app.repositories.analysis_repo import AnalysisRepository
from app.repositories.search import MessageSearch
from app.schemas.ai import AnalysisResult, DetectedAction, EmailAnalysis, ExtractedData
from app.schemas.messages import (
    ActivityEvent,
    CategoryCount,
    DashboardStats,
    InboxPage,
    MessageDetail,
    MessageSummary,
)
from app.services.message_service import InboxFilters, MessageNotFound, MessageRepository


def _category_from_row(row: CategoryRow | None, raw: str | None = None) -> Category:
    slug = row.slug if row is not None else (raw or Category.OTROS.value)
    try:
        return Category(slug)
    except ValueError:
        return Category.OTROS


def _analysis_from_row(row: MessageAnalysis | None) -> EmailAnalysis | None:
    if row is None or row.status != "analyzed" or not row.summary:
        return None
    category_raw = row.category_raw or (row.category.slug if row.category else Category.OTROS.value)
    return EmailAnalysis(
        summary=row.summary,
        category=_category_from_row(row.category, row.category_raw),
        category_raw=category_raw,
        priority=Priority(row.priority) if row.priority in Priority._value2member_map_ else Priority.MEDIA,
        extracted=ExtractedData.model_validate(row.extracted_json or {}),
        actions=[DetectedAction.model_validate(item) for item in row.actions_json or []],
    )


def _provider_from_row(row: MessageAnalysis | None) -> AIProviderKind | None:
    if row is None:
        return None
    try:
        return AIProviderKind(row.provider_id)
    except ValueError:
        return AIProviderKind.MOCK


def _usage_value(row: MessageAnalysis | None, key: str) -> int | None:
    if row is None:
        return None
    value = (row.external_usage_json or {}).get(key)
    return int(value) if isinstance(value, int) else None


class SqlMessageRepository:
    """Implementación persistente del contrato ``MessageRepository``."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        engine: Engine,
        *,
        search_mode: str | None = None,
    ) -> None:
        self._sessions = sessions
        self._engine = engine
        self._search = MessageSearch(engine, mode=search_mode)
        self._analyses = AnalysisRepository(sessions)

    def list(self, filters: InboxFilters) -> InboxPage:
        with self._sessions() as session:
            stmt = select(MessageRow)
            if filters.q.strip():
                ids = self._search.matching_ids(session, filters.q)
                if ids is not None:
                    if not ids:
                        return InboxPage(items=[], total=0, page=1, size=max(filters.size, 1), total_pages=1)
                    stmt = stmt.where(MessageRow.id.in_(ids))
            if filters.account_id:
                stmt = stmt.where(MessageRow.account_id == filters.account_id)
            if filters.category:
                stmt = stmt.where(MessageRow.category.has(CategoryRow.slug == filters.category))
            if filters.priority:
                stmt = stmt.where(MessageRow.priority == filters.priority)
            if filters.status:
                stmt = stmt.where(MessageRow.analysis_status == filters.status)

            total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
            size = max(filters.size, 1)
            total_pages = max((total + size - 1) // size, 1)
            page = min(max(filters.page, 1), total_pages)

            ordered = stmt.order_by(self._order_by(filters.sort)).limit(size).offset((page - 1) * size)
            rows = list(session.scalars(ordered))
            return InboxPage(
                items=[self._summary(row) for row in rows],
                total=total,
                page=page,
                size=size,
                total_pages=total_pages,
            )

    def get(self, message_id: str) -> MessageDetail | None:
        with self._sessions() as session:
            row = session.get(MessageRow, message_id)
            if row is None:
                return None
            analysis = row.current_analysis
            summary = self._summary(row)
            return MessageDetail(
                id=summary.id,
                sender_name=summary.sender_name,
                sender_email=summary.sender_email,
                subject=summary.subject,
                snippet=summary.snippet,
                sent_at=summary.sent_at,
                category=summary.category,
                priority=summary.priority,
                status=summary.status,
                is_cloud=summary.is_cloud,
                recipients=list(row.recipients_json or []),
                body_text=row.body_text,
                analysis=_analysis_from_row(analysis),
                provider=_provider_from_row(analysis),
                model=analysis.model_name if analysis else None,
                prompt_version=analysis.prompt_version if analysis else None,
                input_tokens=_usage_value(analysis, "input_tokens"),
                output_tokens=_usage_value(analysis, "output_tokens"),
            )

    def stats(self) -> DashboardStats:
        with self._sessions() as session:
            total = int(session.scalar(select(func.count()).select_from(MessageRow)) or 0)
            analyzed = int(
                session.scalar(
                    select(func.count()).where(MessageRow.analysis_status == AnalysisStatus.ANALYZED.value)
                )
                or 0
            )
            priority = int(
                session.scalar(select(func.count()).where(MessageRow.priority == Priority.ALTA.value)) or 0
            )
            counts = {
                slug: int(count)
                for slug, count in session.execute(
                    select(CategoryRow.slug, func.count(MessageRow.id))
                    .join(MessageRow, MessageRow.category_id == CategoryRow.id)
                    .group_by(CategoryRow.slug)
                )
            }
            return DashboardStats(
                total=total,
                analyzed=analyzed,
                pending=total - analyzed,
                priority=priority,
                category_counts=[
                    CategoryCount(category=category, count=counts[category.value])
                    for category in Category
                    if counts.get(category.value, 0) > 0
                ],
            )

    def pending_ids(self, limit: int = 50, account_id: str | None = None) -> list[str]:
        """Identificadores sin analizar, de más reciente a más antiguo."""

        with self._sessions() as session:
            stmt = select(MessageRow.id).where(
                MessageRow.analysis_status != AnalysisStatus.ANALYZED.value
            )
            if account_id:
                stmt = stmt.where(MessageRow.account_id == account_id)
            stmt = stmt.order_by(MessageRow.sent_at.desc()).limit(max(limit, 1))
            return list(session.scalars(stmt))

    def activity(self, limit: int = 8) -> list[ActivityEvent]:
        with self._sessions() as session:
            rows = list(
                session.scalars(
                    select(ActivityRow).order_by(ActivityRow.created_at.desc()).limit(max(limit, 0))
                )
            )
            return [
                ActivityEvent(
                    id=row.id,
                    kind=row.event_type,
                    title_key=row.message,
                    created_at=row.created_at,
                    level=row.level,
                )
                for row in rows
            ]

    def store_analysis(self, message_id: str, result: AnalysisResult) -> None:
        """Compatibilidad con el contrato de Fase 1; delega en ``AnalysisRepository``."""

        self._analyses.save(message_id, result)

    @staticmethod
    def _summary(row: MessageRow) -> MessageSummary:
        return MessageSummary(
            id=row.id,
            sender_name=row.sender_name,
            sender_email=row.sender_email,
            subject=row.subject,
            snippet=row.body_text.replace("\n", " ")[:128],
            sent_at=row.sent_at,
            category=_category_from_row(row.category),
            priority=(
                Priority(row.priority)
                if row.priority in Priority._value2member_map_
                else Priority.MEDIA
            ),
            status=(
                AnalysisStatus(row.analysis_status)
                if row.analysis_status in AnalysisStatus._value2member_map_
                else AnalysisStatus.PENDING
            ),
            is_cloud=row.is_cloud,
        )

    @staticmethod
    def _order_by(sort: str):
        if sort == "oldest":
            return MessageRow.sent_at.asc()
        if sort == "sender":
            return func.lower(MessageRow.sender_name).asc()
        if sort == "priority":
            order = case(
                (MessageRow.priority == Priority.ALTA.value, 0),
                (MessageRow.priority == Priority.MEDIA.value, 1),
                else_=2,
            )
            return order.asc(), MessageRow.sent_at.desc()
        return MessageRow.sent_at.desc()


def build_message_repository(
    sessions: sessionmaker[Session], engine: Engine
) -> MessageRepository:
    return SqlMessageRepository(sessions, engine)


__all__ = ["MessageNotFound", "SqlMessageRepository", "build_message_repository"]
