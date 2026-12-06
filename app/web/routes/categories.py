"""Ruta de categorías."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.config import Settings
from app.domain.quota import QuotaGate
from app.services.message_service import MessageRepository
from app.web.context import render_page
from app.web.deps import get_message_repository, get_quota_gate, get_settings_dep

router = APIRouter()


@router.get("/categories", name="categories")
def categories(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
):
    stats = messages.stats()
    max_count = max((item.count for item in stats.category_counts), default=1) or 1
    return render_page(
        request,
        "pages/categories.html",
        active="categories",
        settings=settings,
        quota=quota_gate.snapshot(),
        category_counts=stats.category_counts,
        max_count=max_count,
    )
