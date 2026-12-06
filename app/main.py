"""Punto de entrada de MailBrain (Fase 7: demo local lista para entrega)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.logging_conf import setup_logging
from app.security.headers import security_headers_middleware
from app.web.context import render_page
from app.web.deps import demo_quota, demo_settings, prepare_database, recover_sync_runs
from app.web.routes import (
    activity,
    categories,
    dashboard,
    health,
    inbox,
    messages,
    oauth_routes,
    preflight,
    settings,
)

setup_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Inicializa esquema, Alembic y datos ficticios antes de atender peticiones."""

    setup_logging()
    prepare_database()
    recover_sync_runs()
    yield


app = FastAPI(
    title="MailBrain",
    description="Automatización inteligente de correo — demo local (Fase 7)",
    version=__version__,
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=demo_settings().allowed_hosts_list,
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
    return await security_headers_middleware(request, call_next)


_STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

app.include_router(health.router)
app.include_router(dashboard.router)
app.include_router(inbox.router)
app.include_router(messages.router)
app.include_router(categories.router)
app.include_router(activity.router)
app.include_router(settings.router)
app.include_router(preflight.router)
app.include_router(oauth_routes.router)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse(url="/dashboard", status_code=302)


@app.exception_handler(404)
def not_found_handler(request: Request, exc: Exception) -> object:
    return render_page(
        request,
        "pages/not_found.html",
        active="",
        settings=demo_settings(),
        quota=demo_quota().snapshot(),
        status_code=404,
    )
