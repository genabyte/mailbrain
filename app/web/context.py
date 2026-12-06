"""Utilidades comunes de renderizado para todas las plantillas."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import Settings
from app.domain.enums import Category
from app.i18n import t
from app.web.security import csrf_token_for, set_csrf_cookie

_TEMPLATE_DIR = Path(__file__).parent / "templates"

templates = Jinja2Templates(directory=str(_TEMPLATE_DIR))


def _format_datetime(value: datetime | str | None) -> str:
    if isinstance(value, datetime):
        return value.strftime("%d %b %Y · %H:%M")
    return value or ""


def _category_label(value: str | Category) -> str:
    slug = value.value if isinstance(value, Category) else value
    return t(f"category.{slug}")


def _priority_label(value: str) -> str:
    return t(f"priority.{value}")


def _status_label(value: str) -> str:
    return t(f"status.{value}")


templates.env.globals.update(
    t=t,
    category_label=_category_label,
    priority_label=_priority_label,
    status_label=_status_label,
    app_version="1.0.0-demo",
)
templates.env.filters["format_datetime"] = _format_datetime


def _default_provider_view() -> dict[str, Any]:
    """Estado seguro del proveedor activo; se importa tarde para evitar ciclos."""

    from app.web.deps import get_provider_view

    return get_provider_view()  # type: ignore[return-value]


def render_page(
    request: Request,
    name: str,
    *,
    active: str,
    settings: Settings,
    quota: Any,
    status_code: int = 200,
    **context: Any,
) -> HTMLResponse:
    """Renderiza una página completa con el contexto compartido del layout."""

    token = csrf_token_for(request)
    response = templates.TemplateResponse(
        request,
        name,
        {
            "request": request,
            "active": active,
            "settings": settings,
            "quota": quota,
            "provider": _default_provider_view(),
            "csrf_token": token,
            **context,
        },
    )
    set_csrf_cookie(request, response, token)
    response.status_code = status_code
    return response


def render_fragment(name: str, **context: Any) -> HTMLResponse:
    """Renderiza un parcial HTMX u OOB."""

    html = templates.env.get_template(name).render(**context)
    return HTMLResponse(html)
