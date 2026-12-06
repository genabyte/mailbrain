"""Cabeceras de seguridad de la demo local (Fase 7).

Todo se sirve desde el propio origen: HTMX, CSS, JS, iconos y fuentes. No hay
CDN ni llamadas a terceros, por lo que CSP puede ser estricto e incluir
``connect-src 'self'``. No se permite ``unsafe-inline``: los pocos estilos
dinámicos se refactorizaron a elementos ``<progress>`` y SVG.
"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import Response

CONTENT_SECURITY_POLICY = (
    "default-src 'none'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "style-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def apply_security_headers(response: Response) -> Response:
    """Añade las cabeceras a cualquier respuesta, incluidos estáticos y 404."""

    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


async def security_headers_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    response = await call_next(request)
    return apply_security_headers(response)


__all__ = [
    "CONTENT_SECURITY_POLICY",
    "SECURITY_HEADERS",
    "apply_security_headers",
    "security_headers_middleware",
]
