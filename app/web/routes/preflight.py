"""Preflight local: comprobaciones sin contactar con ningún servicio externo.

Esta página solo lee estado local (Python, SQLite, Alembic, PATH, variables de
entorno y ficheros). No llama a ``test_connection`` ni a ``list_models``: por
diseño no puede producir tráfico de red ni enviar correos.
"""

from __future__ import annotations

import shutil
import sys
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from app.config import Settings
from app.db.base import database_status, ping, table_count, table_names
from app.db.migrations import migrations_enabled
from app.domain.quota import QuotaGate
from app.i18n import t
from app.security.crypto import key_source
from app.security.headers import SECURITY_HEADERS
from app.web.context import render_page
from app.web.deps import (
    get_database_engine,
    get_provider_secrets,
    get_quota_gate,
    get_settings_dep,
    get_settings_repository,
)

router = APIRouter()

_OK = "ok"
_OPTIONAL = "optional"
_MISSING = "missing"


def _check(label: str, status: str, detail: str) -> dict[str, str]:
    return {"label": label, "status": status, "detail": detail}


def _revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        if not inspect(connection).has_table("alembic_version"):
            return None
        row = connection.exec_driver_sql("SELECT version_num FROM alembic_version").fetchone()
    return str(row[0]) if row else None


def _local_checks(
    engine: Engine,
    settings: Settings,
    model: str,
    openai_source: str,
) -> list[dict[str, str]]:
    checks = [
        _check(
            t("preflight.check.python"),
            _OK,
            t("preflight.python_ok", version=".".join(map(str, sys.version_info[:3]))),
        )
    ]

    status = database_status()
    try:
        reachable = ping(engine)
    except Exception:
        reachable = False
    checks.append(
        _check(
            t("preflight.check.database"),
            _OK if reachable else _MISSING,
            t("preflight.database_ok", backend=status["backend"]),
        )
    )

    expected = len(table_names())
    found = table_count(engine) if reachable else 0
    checks.append(
        _check(
            t("preflight.check.schema"),
            _OK if found >= expected else _MISSING,
            t("preflight.schema_ok", count=found),
        )
    )

    revision = _revision(engine) if reachable else None
    if revision:
        migration_check = _check(
            t("preflight.check.migrations"), _OK, t("preflight.migrations_ok", revision=revision)
        )
    elif status["memory"] or not migrations_enabled():
        migration_check = _check(
            t("preflight.check.migrations"), _OPTIONAL, t("preflight.migrations_optional")
        )
    else:
        migration_check = _check(
            t("preflight.check.migrations"), _MISSING, t("preflight.migrations_optional")
        )
    checks.append(migration_check)

    source = key_source()
    checks.append(
        _check(
            t("preflight.check.crypto"),
            _OK if source != "none" else _OPTIONAL,
            t("preflight.crypto_ok", source=source)
            if source != "none"
            else t("preflight.crypto_missing"),
        )
    )

    ollama = shutil.which("ollama")
    checks.append(
        _check(
            t("preflight.check.ollama"),
            _OK if ollama else _OPTIONAL,
            t("preflight.ollama_ok") if ollama else t("preflight.ollama_missing"),
        )
    )
    checks.append(
        _check(t("preflight.check.model"), _OK, t("preflight.model_ok", model=model))
    )

    has_graph = bool(settings.graph_client_id.strip())
    checks.append(
        _check(
            t("preflight.check.graph"),
            _OK if has_graph else _OPTIONAL,
            t("preflight.graph_ok") if has_graph else t("preflight.graph_missing"),
        )
    )

    checks.append(
        _check(
            t("preflight.check.openai"),
            _OK if openai_source != "none" else _OPTIONAL,
            t("preflight.openai_ok", source=openai_source)
            if openai_source != "none"
            else t("preflight.openai_missing"),
        )
    )

    secured = bool(settings.allowed_hosts_list) and bool(
        SECURITY_HEADERS.get("Content-Security-Policy")
    )
    checks.append(
        _check(
            t("preflight.check.security"),
            _OK if secured else _MISSING,
            t("preflight.security_ok"),
        )
    )
    return checks


@router.get("/preflight", name="preflight")
def preflight(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    quota_gate: QuotaGate = Depends(get_quota_gate),
    engine: Engine = Depends(get_database_engine),
    repository: Any = Depends(get_settings_repository),
    secrets: Any = Depends(get_provider_secrets),
) -> Any:
    model = str(repository.get("ai.model", "qwen2.5:7b-instruct"))
    checks = _local_checks(engine, settings, model, secrets.source("openai"))
    pending = any(item["status"] == _MISSING for item in checks)
    return render_page(
        request,
        "pages/preflight.html",
        active="preflight",
        settings=settings,
        quota=quota_gate.snapshot(),
        checks=checks,
        pending=pending,
    )
