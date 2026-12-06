"""Ruta de actividad/historial."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.config import Settings
from app.domain.quota import QuotaGate
from app.services.message_service import MessageRepository
from app.web.context import render_page
from app.web.deps import get_message_repository, get_quota_gate, get_settings_dep

router = APIRouter()


@router.get("/activity", name="activity")
def activity(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
):
    return render_page(
        request,
        "pages/activity.html",
        active="activity",
        settings=settings,
        quota=quota_gate.snapshot(),
        events=messages.activity(20),
    )
