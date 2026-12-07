"""Vista de detalle de correo y flujo de análisis con proveedor seleccionable."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import Response

from app.ai.base import ProviderError
from app.config import Settings
from app.domain.quota import QuotaExceeded, QuotaGate
from app.i18n import t
from app.schemas.ai import AnalysisResult
from app.services.analysis import AnalysisService
from app.services.batch_analysis import BatchAnalysisService, BatchBusy
from app.services.export import FORMATS, content_disposition, export_message
from app.services.message_service import MessageNotFound, MessageRepository
from app.web.context import render_fragment, render_page
from app.web.deps import (
    get_analysis_service,
    get_batch_service,
    get_message_repository,
    get_provider_view,
    get_quota_gate,
    get_settings_dep,
    provider_view_for,
)
from app.web.security import require_csrf

router = APIRouter()

# Límite de trabajo por lote: la cuota mensual y la paciencia del usuario.
MAX_PENDING = 50


def _analysis_provider_view(message: object, *, result: AnalysisResult | None = None) -> dict[str, object]:
    """Sello del proveedor que generó (o generará) el análisis mostrado."""

    if result is not None:
        return provider_view_for(result.provider.value, model=result.model)
    provider = getattr(message, "provider", None)
    if provider is not None:
        return provider_view_for(provider.value, model=getattr(message, "model", None))
    return get_provider_view()


@router.get("/messages/{message_id}", name="message-detail")
def message_detail(
    message_id: str,
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
):
    message = messages.get(message_id)
    if message is None:
        raise HTTPException(status_code=404, detail="message_not_found")

    return render_page(
        request,
        "pages/message.html",
        active="inbox",
        settings=settings,
        quota=quota_gate.snapshot(),
        message=message,
        result=None,
        analysis_provider=_analysis_provider_view(message),
        export_formats=FORMATS,
    )


@router.get("/messages/{message_id}/export/{fmt}", name="message-export")
def export_message_data(
    message_id: str,
    fmt: str,
    messages: MessageRepository = Depends(get_message_repository),
):
    message = messages.get(message_id)
    if message is None:
        raise HTTPException(status_code=404, detail="message_not_found")
    if message.analysis is None:
        raise HTTPException(status_code=404, detail="analysis_not_found")
    try:
        payload = export_message(message, fmt)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="export_format_not_found") from exc

    return Response(
        content=payload.content,
        media_type=payload.media_type,
        headers={"Content-Disposition": content_disposition(message, payload.extension)},
    )


@router.post("/messages/{message_id}/analyze", name="message-analyze")
def analyze_message(
    message_id: str,
    request: Request,
    request_id: str | None = Form(None),
    _csrf: None = Depends(require_csrf),
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
    analysis_service: AnalysisService = Depends(get_analysis_service),
):
    message = messages.get(message_id)
    if message is None:
        raise HTTPException(status_code=404, detail="message_not_found")

    active_provider = get_provider_view()
    current_stamp = _analysis_provider_view(message)

    try:
        result: AnalysisResult = analysis_service.analyze(message_id, request_id)
    except QuotaExceeded:
        return render_fragment(
            "partials/analyze_error.html",
            quota=quota_gate.snapshot(),
            provider=active_provider,
            analysis_provider=current_stamp,
            toast_title=t("toast.quota_title"),
            toast_body=t("toast.quota_body"),
        )
    except ProviderError as exc:
        # ``exc.detail`` ya es seguro: nunca contiene claves ni correo.
        return render_fragment(
            "partials/analyze_error.html",
            quota=quota_gate.snapshot(),
            provider=active_provider,
            analysis_provider=current_stamp,
            toast_title=t("provider.error_title"),
            toast_body=t(f"provider.error.{exc.code}"),
        )
    except MessageNotFound as exc:
        raise HTTPException(status_code=404, detail="message_not_found") from exc

    updated = messages.get(message_id)
    return render_fragment(
        "partials/analyze_response.html",
        message=updated,
        result=result,
        quota=quota_gate.snapshot(),
        settings=settings,
        provider=active_provider,
        analysis_provider=_analysis_provider_view(updated or message, result=result),
        export_formats=FORMATS,
        toast_title=t("toast.analysis_title"),
        toast_body=t("toast.analysis_body"),
    )


# ---------- Análisis en bloque (Fase 9) ----------


def _batch_panel(
    quota_gate: QuotaGate,
    *,
    job: object | None = None,
    error: str = "",
) -> object:
    return render_fragment(
        "partials/batch_panel.html",
        job=job,
        error=error,
        oob=True,
        quota=quota_gate.snapshot(),
    )


@router.post("/messages/analyze-batch", name="messages-analyze-batch")
def analyze_batch(
    background_tasks: BackgroundTasks,
    scope: str = Form("selected"),
    message_id: list[str] | None = Form(None),
    account_id: str = Form(""),
    confirm_cloud: bool = Form(False),
    _csrf: None = Depends(require_csrf),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
    batch_service: BatchAnalysisService = Depends(get_batch_service),
):
    """Inicia un lote secuencial sobre la selección o sobre los pendientes."""

    if scope not in {"selected", "pending"}:
        return _batch_panel(quota_gate, error="invalid_scope")

    provider = get_provider_view()
    is_cloud = bool(provider.get("is_cloud"))
    if is_cloud and not confirm_cloud:
        return _batch_panel(quota_gate, error="cloud_confirm")

    if quota_gate.snapshot().exhausted:
        return _batch_panel(quota_gate, error="quota")

    if scope == "pending":
        ids = messages.pending_ids(limit=MAX_PENDING, account_id=account_id or None)
        if not ids:
            return _batch_panel(quota_gate, error="no_pending")
    else:
        ids = list(dict.fromkeys(message_id or []))
        if not ids:
            return _batch_panel(quota_gate, error="no_selection")

    try:
        job = batch_service.start(ids, mode=scope, cloud=is_cloud)
    except BatchBusy as busy:
        # Se devuelve el lote en curso para no perder el sondeo de progreso.
        return _batch_panel(quota_gate, job=busy.job, error="busy")

    background_tasks.add_task(batch_service.run, job.id)
    return _batch_panel(quota_gate, job=job)


@router.get("/messages/analyze-batch/{job_id}", name="messages-analyze-batch-status")
def analyze_batch_status(
    job_id: str,
    quota_gate: QuotaGate = Depends(get_quota_gate),
    batch_service: BatchAnalysisService = Depends(get_batch_service),
):
    job = batch_service.get(job_id)
    if job is None:
        return _batch_panel(quota_gate, error="not_found")
    return _batch_panel(quota_gate, job=job)


@router.post("/messages/analyze-batch/{job_id}/cancel", name="messages-analyze-batch-cancel")
def analyze_batch_cancel(
    job_id: str,
    _csrf: None = Depends(require_csrf),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    batch_service: BatchAnalysisService = Depends(get_batch_service),
):
    job = batch_service.cancel(job_id)
    if job is None:
        return _batch_panel(quota_gate, error="not_found")
    return _batch_panel(quota_gate, job=job)


__all__ = ["MAX_PENDING", "router"]
