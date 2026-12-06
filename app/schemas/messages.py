"""Vistas de correo usadas por la interfaz (datos ficticios en Fase 1)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import AIProviderKind, AnalysisStatus, Category, Priority
from app.schemas.ai import EmailAnalysis


class MessageSummary(BaseModel):
    id: str
    sender_name: str
    sender_email: str
    subject: str
    snippet: str
    sent_at: datetime
    category: Category
    priority: Priority
    status: AnalysisStatus
    is_cloud: bool = False


class MessageDetail(MessageSummary):
    recipients: list[str] = Field(default_factory=list)
    body_text: str = ""
    analysis: EmailAnalysis | None = None
    provider: AIProviderKind | None = None
    model: str | None = None
    prompt_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class InboxPage(BaseModel):
    items: list[MessageSummary]
    total: int
    page: int
    size: int
    total_pages: int

    @property
    def start(self) -> int:
        if self.total == 0:
            return 0
        return (self.page - 1) * self.size + 1

    @property
    def end(self) -> int:
        return min(self.page * self.size, self.total)


class CategoryCount(BaseModel):
    category: Category
    count: int


class ActivityEvent(BaseModel):
    id: str
    kind: str
    title_key: str
    created_at: datetime
    level: str = "info"


class DashboardStats(BaseModel):
    total: int
    analyzed: int
    pending: int
    priority: int
    category_counts: list[CategoryCount]
