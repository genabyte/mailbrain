"""Rutas de la bandeja de entrada y fragmentos HTMX."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.config import Settings
from app.domain.enums import AnalysisStatus, Category, MailProviderKind, Priority
from app.domain.quota import QuotaGate
from app.i18n import t
from app.repositories.account_repo import DEMO_ACCOUNT_ID
from app.services.batch_analysis import BatchAnalysisService
from app.services.message_service import InboxFilters, MessageRepository
from app.web.context import render_fragment, render_page
from app.web.deps import (
    get_account_repository,
    get_batch_service,
    get_message_repository,
    get_quota_gate,
    get_settings_dep,
)

router = APIRouter()


def _account_choices() -> tuple[list[dict[str, str]], str]:
    """Opciones del filtro y cuenta real preseleccionada por defecto."""

    accounts = get_account_repository().list()
    choices = [{"id": "", "label": t("inbox.filter.all_accounts")}]
    real_ids: list[str] = []
    for account in accounts:
        label = t("inbox.account.demo") if account.id == DEMO_ACCOUNT_ID else (
            account.display_name or account.email_address or account.id
        )
        choices.append({"id": account.id, "label": label})
        if account.type in (MailProviderKind.IMAP.value, MailProviderKind.GRAPH.value):
            real_ids.append(account.id)
    return choices, (real_ids[0] if real_ids else "")


def _filters(
    q: str,
    account_id: str | None,
    category: str | None,
    priority: str | None,
    status: str | None,
    sort: str,
    page: int,
    size: int,
) -> InboxFilters:
    _choices, default_account = _account_choices()
    selected = default_account if account_id is None else account_id
    return InboxFilters(
        q=q,
        account_id=selected or None,
        category=category or None,
        priority=priority or None,
        status=status or None,
        sort=sort,
        page=page,
        size=size,
    )


@router.get("/inbox", name="inbox")
def inbox(
    request: Request,
    q: str = Query(""),
    account_id: str | None = Query(None),
    category: str | None = Query(None),
    priority: str | None = Query(None),
    status: str | None = Query(None),
    sort: str = Query("recent"),
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=5, le=50),
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
    batch_service: BatchAnalysisService = Depends(get_batch_service),
):
    filters = _filters(q, account_id, category, priority, status, sort, page, size)
    accounts, _default_account = _account_choices()
    return render_page(
        request,
        "pages/inbox.html",
        active="inbox",
        settings=settings,
        quota=quota_gate.snapshot(),
        page_data=messages.list(filters),
        filters=filters,
        accounts=accounts,
        categories=list(Category),
        priorities=list(Priority),
        statuses=list(AnalysisStatus),
        batch_job=batch_service.active(),
    )


@router.get("/inbox/results", name="inbox-results")
def inbox_results(
    q: str = Query(""),
    account_id: str | None = Query(None),
    category: str | None = Query(None),
    priority: str | None = Query(None),
    status: str | None = Query(None),
    sort: str = Query("recent"),
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=5, le=50),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    messages: MessageRepository = Depends(get_message_repository),
):
    filters = _filters(q, account_id, category, priority, status, sort, page, size)
    return render_fragment(
        "partials/inbox_results.html",
        page_data=messages.list(filters),
        filters=filters,
    )
