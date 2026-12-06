"""Rutas OAuth2 de Microsoft Graph (login, callback y desconexión).

El callback es un GET redirigido por Microsoft; se protege con ``state`` de un
solo uso en cookie, no con CSRF. Las operaciones POST sí usan CSRF.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.responses import Response as HttpResponse

from app.i18n import t
from app.mail.base import InteractionRequired
from app.repositories.oauth_repo import DEFAULT_GRAPH_ACCOUNT_ID
from app.services.graph_service import GraphService, OAuthFlowError
from app.services.sync_service import SyncService
from app.web.context import render_fragment
from app.web.deps import get_graph_service, get_sync_service
from app.web.security import STATE_SAFE_CODES, require_csrf, set_oauth_state_cookie

router = APIRouter()

def _redirect(error: str | None = None, connected: bool = False) -> RedirectResponse:
    params = ""
    if error:
        code = error if error in STATE_SAFE_CODES else "token_exchange_failed"
        params = f"?graph_error={code}"
    elif connected:
        params = "?graph=connected"
    return RedirectResponse(url=f"/settings{params}#microsoft", status_code=302)


def _graph_response(service: GraphService, title_key: str, body_key: str, **kwargs: object) -> HTMLResponse:
    return render_fragment(
        "partials/settings_microsoft_response.html",
        graph=service.view(),
        oob=True,
        toast_title=t(title_key),
        toast_body=t(body_key, **kwargs),
    )


@router.get("/auth/graph/login", name="auth-graph-login", include_in_schema=False)
def graph_login(service: GraphService = Depends(get_graph_service)) -> HttpResponse:
    try:
        url, state = service.begin_login()
    except OAuthFlowError as exc:
        return _redirect(exc.code)
    response = RedirectResponse(url=url, status_code=302)
    set_oauth_state_cookie(response, state)
    return response


@router.get("/auth/graph/callback", name="auth-graph-callback", include_in_schema=False)
def graph_callback(
    request: Request,
    service: GraphService = Depends(get_graph_service),
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
) -> HttpResponse:
    cookie_state = request.cookies.get("mailbrain_oauth_state", "")
    if error:
        return _clear_state(_redirect("interaction_required"))
    if not code or not state:
        return _clear_state(_redirect("invalid_state"))
    try:
        service.complete_login(code=code, state=state, cookie_state=cookie_state)
    except OAuthFlowError as exc:
        return _clear_state(_redirect(exc.code))
    except InteractionRequired:
        return _clear_state(_redirect("interaction_required"))
    return _clear_state(_redirect(connected=True))


def _clear_state(response: HttpResponse) -> HttpResponse:
    response.delete_cookie("mailbrain_oauth_state", path="/")
    return response


@router.post("/auth/graph/disconnect", name="auth-graph-disconnect", include_in_schema=False)
def graph_disconnect(
    _csrf: None = Depends(require_csrf),
    service: GraphService = Depends(get_graph_service),
) -> HTMLResponse:
    service.disconnect()
    return _graph_response(
        service,
        "settings.microsoft.disconnected_title",
        "settings.microsoft.disconnected_body",
    )


@router.post("/auth/graph/sync", name="auth-graph-sync", include_in_schema=False)
def graph_sync(
    background_tasks: BackgroundTasks,
    _csrf: None = Depends(require_csrf),
    sync_service: SyncService = Depends(get_sync_service),
) -> HTMLResponse:
    run = sync_service.prepare_sync(DEFAULT_GRAPH_ACCOUNT_ID, force=True)
    if run is not None and run.status.value == "running":
        background_tasks.add_task(sync_service.run_batch, run.id)
    return render_fragment("partials/graph_sync_status.html", run=run)


@router.post("/auth/graph/messages/delete", name="auth-graph-messages-delete", include_in_schema=False)
def graph_delete_messages(
    _csrf: None = Depends(require_csrf),
    service: GraphService = Depends(get_graph_service),
) -> HTMLResponse:
    count = service.delete_local_messages()
    return _graph_response(
        service,
        "settings.microsoft.deleted_title",
        "settings.microsoft.deleted_body",
        count=count,
    )


__all__ = ["router"]
