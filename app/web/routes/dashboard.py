"""Ruta del dashboard."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.config import Settings
from app.domain.enums import AIProviderKind
from app.domain.quota import QuotaGate
from app.services.message_service import MessageRepository
from app.web.context import render_page
from app.web.deps import get_message_repository, get_quota_gate, get_settings_dep

router = APIRouter()

@router.get("/dashboard", name="dashboard")
def dashboard(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
):
    stats = messages.stats()
    max_count = max((item.count for item in stats.category_counts), default=1) or 1

    donut_segments: list[dict[str, str | float]] = []
    offset = 0.0
    for item in stats.category_counts:
        length = (item.count / stats.total * 100) if stats.total else 0.0
        donut_segments.append(
            {
                "slug": item.category.value,
                "length": round(length, 2),
                "offset": round(offset, 2),
            }
        )
        offset += length

    return render_page(
        request,
        "pages/dashboard.html",
        active="dashboard",
        settings=settings,
        quota=quota_gate.snapshot(),
        stats=stats,
        max_count=max_count,
        donut_segments=donut_segments,
        planned_model="qwen2.5:7b-instruct",
        planned_provider=AIProviderKind.OLLAMA.value,
        activities=messages.activity(6),
    )
