"""Protección CSRF ligera para la demo local (patrón double-submit cookie).

El token se entrega en dos canales:

* una cookie ``HttpOnly`` (no legible desde JavaScript), y
* una etiqueta ``<meta name="csrf-token">`` que HTMX reenvía como cabecera.

En el servidor se comparan ambos valores con ``compare_digest``. No se usa
estado en memoria: cualquier reinicio del proceso mantiene la protección
mientras la cookie siga siendo válida en el navegador.

En fases posteriores con cuentas reales este módulo puede sustituirse por un
token por sesión sin tocar las plantillas ni las rutas.
"""

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request
from fastapi.responses import Response

from app.security.oauth import STATE_COOKIE, STATE_TTL_MINUTES

CSRF_COOKIE = "mailbrain_csrf"
CSRF_HEADER = "X-CSRF-Token"
STATE_SAFE_CODES = frozenset(
    {
        "graph_not_configured",
        "invalid_state",
        "missing_code",
        "token_exchange_failed",
        "interaction_required",
        "consent_required",
    }
)


def set_oauth_state_cookie(response: Response, state: str) -> None:
    """Cookie de state HttpOnly y SameSite=Strict con TTL de 5 minutos."""

    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_TTL_MINUTES * 60,
        httponly=True,
        # El callback de Microsoft es una navegación cross-site: con Strict el
        # navegador no enviaría la cookie de state y el flujo PKCE fallaría.
        samesite="lax",
        secure=False,  # demo local por http://127.0.0.1
        path="/",
    )


def csrf_token_for(request: Request) -> str:
    """Devuelve el token vigente o genera uno nuevo si no existe / es inválido."""

    token = request.cookies.get(CSRF_COOKIE, "")
    if len(token) < 32:
        token = secrets.token_urlsafe(32)
    return token


def set_csrf_cookie(request: Request, response: Response, token: str) -> None:
    """Fija la cookie solo cuando el navegador todavía no la tiene."""

    if request.cookies.get(CSRF_COOKIE) != token:
        response.set_cookie(
            CSRF_COOKIE,
            token,
            httponly=True,
            samesite="strict",
            secure=False,  # la demo se sirve por http://127.0.0.1
            path="/",
        )


def require_csrf(request: Request) -> None:
    """Dependencia FastAPI: rechaza peticiones sin token CSRF válido."""

    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get(CSRF_HEADER, "")
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="csrf_invalid")


__all__ = [
    "CSRF_COOKIE",
    "CSRF_HEADER",
    "STATE_SAFE_CODES",
    "csrf_token_for",
    "require_csrf",
    "set_csrf_cookie",
    "set_oauth_state_cookie",
]
