"""Rutas de configuración: cuenta IMAP, proveedor de IA, clave y cuota."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from app.config import Settings
from app.domain.enums import MailAuthMethod, SyncStatus
from app.domain.quota import QuotaGate
from app.i18n import available_locales, t
from app.repositories.account_repo import DEMO_ACCOUNT_ID
from app.repositories.oauth_repo import DEFAULT_GRAPH_ACCOUNT_ID
from app.services.graph_service import GraphService
from app.services.provider_service import ProviderService
from app.services.sync_service import SyncService
from app.web.context import render_fragment, render_page
from app.web.deps import (
    get_account_repository,
    get_graph_service,
    get_provider_service,
    get_quota_gate,
    get_settings_dep,
    get_sync_service,
)
from app.web.security import require_csrf

router = APIRouter()


def _mail_context(sync_service: SyncService):  # type: ignore[no-untyped-def]
    mail = sync_service.account_view() or get_account_repository().view(DEMO_ACCOUNT_ID)
    return mail, sync_service.latest_run()


@router.get("/settings", name="settings")
def settings_page(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    provider_service: ProviderService = Depends(get_provider_service),
    sync_service: SyncService = Depends(get_sync_service),
    graph_service: GraphService = Depends(get_graph_service),
    graph_error: str | None = Query(None),
    graph: str | None = Query(None),
):
    mail, sync_run = _mail_context(sync_service)
    return render_page(
        request,
        "pages/settings.html",
        active="settings",
        settings=settings,
        quota=quota_gate.snapshot(),
        provider=provider_service.snapshot().as_dict(),
        mail=mail,
        sync_run=sync_run,
        graph=graph_service.view(),
        graph_run=sync_service.latest_run(DEFAULT_GRAPH_ACCOUNT_ID),
        graph_notice=graph_error or ("connected" if graph == "connected" else ""),
        locales=available_locales(),
    )


def _save_response(provider_service: ProviderService, quota_gate: QuotaGate, title_key: str) -> object:
    return render_fragment(
        "partials/settings_ai_response.html",
        provider=provider_service.snapshot().as_dict(),
        quota=quota_gate.snapshot(),
        oob=True,
        toast_title=t(title_key),
        toast_body=t("settings.ai.saved_body"),
    )


def _mail_response(sync_service: SyncService, title_key: str, body_key: str) -> HTMLResponse:
    mail, sync_run = _mail_context(sync_service)
    return render_fragment(
        "partials/settings_mail_response.html",
        mail=mail,
        sync_run=sync_run,
        oob=True,
        toast_title=t(title_key),
        toast_body=t(body_key),
    )


def _sync_status_response(sync_service: SyncService, run_id: str | None) -> HTMLResponse:
    run = sync_service.get_run(run_id) if run_id else sync_service.latest_run()
    return render_fragment("partials/mail_sync_status.html", run=run)


def _validate_provider(provider_service: ProviderService, provider_id: str) -> None:
    if not provider_service.knows(provider_id):
        raise HTTPException(status_code=400, detail="unknown_provider")


# ---------- IMAP (Fase 4) ----------


@router.post("/settings/mail", name="settings-mail-save")
def save_mail(
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
    display_name: str = Form("Buzón IMAP"),
    email_address: str = Form(""),
    host: str = Form(""),
    port: int = Form(993),
    use_ssl: bool = Form(False),
    auth_method: str = Form("password"),
    username: str = Form(""),
    password: str = Form(""),
    clear_secret: bool = Form(False),
    folder: str = Form("INBOX"),
):
    try:
        method = MailAuthMethod(auth_method)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid_auth_method") from None
    try:
        sync_service.save_account(
            host=host,
            port=port,
            use_ssl=use_ssl,
            username=username,
            auth_method=method,
            folder=folder,
            display_name=display_name,
            email_address=email_address,
            secret=password,
            clear_secret=clear_secret,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return _mail_response(
        sync_service,
        "settings.mail.saved_title",
        "settings.mail.saved_body",
    )


@router.post("/settings/mail/test", name="settings-mail-test")
def test_mail(
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
):
    status = sync_service.test_connection()
    return render_fragment("partials/mail_test_result.html", status=status)


@router.post("/settings/mail/sync", name="settings-mail-sync")
def sync_mail(
    background_tasks: BackgroundTasks,
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
):
    run = sync_service.prepare_sync()
    if run is not None and run.status in (SyncStatus.RUNNING, SyncStatus.INTERRUPTED):
        background_tasks.add_task(sync_service.run_batch, run.id)
    return _sync_status_response(sync_service, run.id if run else None)


@router.post("/settings/mail/repair", name="settings-mail-repair")
def repair_mail(
    background_tasks: BackgroundTasks,
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
):
    """Borra correos mal parseados y vuelve a descargarlos con cabeceras."""

    _removed, run = sync_service.prepare_repair()
    if run is not None and run.status in (SyncStatus.RUNNING, SyncStatus.INTERRUPTED):
        background_tasks.add_task(sync_service.run_repair, run.id)
    return _sync_status_response(sync_service, run.id if run else None)


@router.post("/settings/mail/sync/{run_id}/pause", name="settings-mail-pause")
def pause_mail_sync(
    run_id: str,
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
):
    run = sync_service.pause(run_id)
    return _sync_status_response(sync_service, run.id if run else None)


@router.post("/settings/mail/sync/{run_id}/resume", name="settings-mail-resume")
def resume_mail_sync(
    background_tasks: BackgroundTasks,
    run_id: str,
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
):
    current = sync_service.get_run(run_id)
    if current is not None and current.status in (SyncStatus.PAUSED, SyncStatus.INTERRUPTED):
        background_tasks.add_task(sync_service.resume, run_id)
    return _sync_status_response(sync_service, run_id)


# ---------- IA (Fase 3) ----------


@router.post("/settings/provider", name="settings-provider-save")
def save_provider(
    _csrf: None = Depends(require_csrf),
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    provider_service: ProviderService = Depends(get_provider_service),
    provider_id: str = Form("mock"),
    local_model: str = Form("qwen2.5:7b-instruct"),
    cloud_model: str = Form("gpt-4o-mini"),
    api_key: str = Form(""),
    consent_given: bool = Form(False),
    clear_key: bool = Form(False),
    timeout_s: float = Form(180.0),
):
    _validate_provider(provider_service, provider_id)
    model = cloud_model.strip() if provider_id == "openai" else local_model.strip()
    try:
        provider_service.save(
            provider_id,
            model,
            api_key,
            consent_given=consent_given,
            clear_key=clear_key,
            ui_locale=settings.ui_locale,
            timeout_s=timeout_s,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return _save_response(provider_service, quota_gate, "settings.ai.saved_title")


@router.post("/settings/provider/revoke", name="settings-provider-revoke")
def revoke_cloud(
    _csrf: None = Depends(require_csrf),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    provider_service: ProviderService = Depends(get_provider_service),
    provider_id: str = Form("openai"),
):
    _validate_provider(provider_service, provider_id)
    provider_service.revoke_cloud(provider_id)
    return _save_response(provider_service, quota_gate, "settings.ai.consent_revoked_title")


@router.post("/settings/provider/test", name="settings-provider-test")
def test_provider(
    _csrf: None = Depends(require_csrf),
    provider_service: ProviderService = Depends(get_provider_service),
    provider_id: str = Form("mock"),
):
    _validate_provider(provider_service, provider_id)
    status = provider_service.test_connection(provider_id)
    return render_fragment(
        "partials/provider_test_result.html",
        status=status,
        provider_id=provider_id,
    )


@router.post("/settings/provider/prewarm", name="settings-provider-prewarm")
def prewarm_provider(
    _csrf: None = Depends(require_csrf),
    provider_service: ProviderService = Depends(get_provider_service),
    provider_id: str = Form("ollama"),
):
    """Carga el modelo local bajo demanda; no analiza correo ni consume cuota."""

    _validate_provider(provider_service, provider_id)
    status = provider_service.prewarm(provider_id)
    return render_fragment(
        "partials/provider_warmup_result.html",
        status=status,
    )


__all__ = ["router"]
