"""Repositorio simulado de mensajes y consultas de la bandeja de entrada."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.data.mock_data import ACTIVITY_EVENTS, MOCK_MESSAGES
from app.domain.enums import AnalysisStatus, Category, Priority
from app.schemas.ai import AnalysisResult
from app.schemas.messages import (
    ActivityEvent,
    CategoryCount,
    DashboardStats,
    InboxPage,
    MessageDetail,
    MessageSummary,
)


class MessageNotFound(Exception):
    """No existe el identificador de mensaje solicitado."""


@dataclass(frozen=True)
class InboxFilters:
    q: str = ""
    account_id: str | None = None
    category: str | None = None
    priority: str | None = None
    status: str | None = None
    sort: str = "recent"
    page: int = 1
    size: int = 10


@runtime_checkable
class MessageRepository(Protocol):
    def list(self, filters: InboxFilters) -> InboxPage: ...

    def get(self, message_id: str) -> MessageDetail | None: ...

    def stats(self) -> DashboardStats: ...

    def activity(self, limit: int = 8) -> list[ActivityEvent]: ...

    def pending_ids(self, limit: int = 50, account_id: str | None = None) -> list[str]: ...

    def store_analysis(self, message_id: str, result: AnalysisResult) -> None: ...


class MockMessageRepository:
    """Datos ficticios en memoria para pruebas; la app usa SqlMessageRepository."""

    def __init__(self, messages: list[MessageDetail] | None = None) -> None:
        # Copia profunda: analizar un correo no debe mutar los fixtures globales.
        self._messages = deepcopy(messages or MOCK_MESSAGES)

    def get(self, message_id: str) -> MessageDetail | None:
        return next((message for message in self._messages if message.id == message_id), None)

    def list(self, filters: InboxFilters) -> InboxPage:
        matched = [message for message in self._messages if self._matches(message, filters)]
        matched.sort(key=lambda message: self._sort_key(message, filters.sort))

        total = len(matched)
        size = max(filters.size, 1)
        total_pages = max((total + size - 1) // size, 1)
        page = min(max(filters.page, 1), total_pages)
        start = (page - 1) * size
        items = [MessageSummary.model_validate(message) for message in matched[start : start + size]]

        return InboxPage(items=items, total=total, page=page, size=size, total_pages=total_pages)

    def stats(self) -> DashboardStats:
        analyzed = sum(1 for message in self._messages if message.status is AnalysisStatus.ANALYZED)
        pending = sum(1 for message in self._messages if message.status is not AnalysisStatus.ANALYZED)
        priority = sum(1 for message in self._messages if message.priority is Priority.ALTA)

        counts: dict[Category, int] = {category: 0 for category in Category}
        for message in self._messages:
            counts[message.category] += 1

        return DashboardStats(
            total=len(self._messages),
            analyzed=analyzed,
            pending=pending,
            priority=priority,
            category_counts=[
                CategoryCount(category=category, count=count)
                for category, count in counts.items()
                if count > 0
            ],
        )

    def activity(self, limit: int = 8) -> list[ActivityEvent]:
        return list(ACTIVITY_EVENTS[: max(limit, 0)])

    def pending_ids(self, limit: int = 50, account_id: str | None = None) -> list[str]:
        pending = [
            message.id
            for message in self._messages
            if message.status is not AnalysisStatus.ANALYZED
        ]
        return pending[: max(limit, 1)]

    def store_analysis(self, message_id: str, result: AnalysisResult) -> None:
        """Actualiza el mensaje simulado tras un análisis correcto."""

        message = self.get(message_id)
        if message is None:
            raise MessageNotFound(message_id)

        message.analysis = result.analysis
        message.status = AnalysisStatus.ANALYZED
        message.category = result.analysis.category
        message.priority = result.analysis.priority
        message.provider = result.provider
        message.model = result.model
        message.prompt_version = result.prompt_version
        message.input_tokens = result.input_tokens
        message.output_tokens = result.output_tokens
        message.is_cloud = result.is_cloud

    @staticmethod
    def _matches(message: MessageDetail, filters: InboxFilters) -> bool:
        query = filters.q.strip().casefold()
        if query:
            fields = (
                message.sender_name,
                message.sender_email,
                message.subject,
                message.body_text,
            )
            haystack = " ".join(fields).casefold()
            if query not in haystack:
                return False

        if filters.category and message.category.value != filters.category:
            return False
        if filters.priority and message.priority.value != filters.priority:
            return False
        return not (filters.status and message.status.value != filters.status)

    @staticmethod
    def _sort_key(message: MessageDetail, sort: str) -> tuple:
        if sort == "oldest":
            return (message.sent_at,)
        if sort == "sender":
            return (message.sender_name.casefold(),)
        if sort == "priority":
            order = {Priority.ALTA: 0, Priority.MEDIA: 1, Priority.BAJA: 2}
            return (order[message.priority], -message.sent_at.timestamp())
        return (-message.sent_at.timestamp(),)


__all__ = ["InboxFilters", "MessageNotFound", "MessageRepository", "MockMessageRepository"]
